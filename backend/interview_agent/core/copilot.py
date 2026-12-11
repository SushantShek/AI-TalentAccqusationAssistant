"""Interviewer copilot: one curated question at a time for a human interviewer.

The ``copilot`` interview format (see :mod:`interview_agent.core.modes`). A human engineer
runs the conversation (on a Teams call or in the room) and the console's interviewer tab
drives this session:

* the curated list is an :class:`InterviewPlan` built from the resume claims
  (``TopicPlanner.generate_copilot_plan``): one topic per claim, two questions each, with an
  answer guide and references for the interviewer only;
* ``next("new_topic")`` hands out the next unasked curated question (or the first of a
  chosen topic); ``next("follow_up")`` asks the conversational model for one follow-up on
  the current topic, steered by how the last answer scored (climb, hold, pivot);
* ``record_answer`` stores the candidate's answer (typed or transcribed), scores it with the
  same answer scorer the live engine uses and returns the :class:`TurnEvaluation` plus the two
  transcript segments (the question as the agent's turn, the answer as the candidate's), so
  the post-interview grader and the report work unchanged.

State is a small JSON document the API keeps in ``interviews.last_checkpoint``; the session
is rebuilt from it on every request, so it survives API restarts and needs no Redis.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

import structlog

from interview_agent.config import Settings, get_settings
from interview_agent.core.levels import ExperienceBand, LadderAction, ladder_action
from interview_agent.core.models import (
    AnswerScore,
    InterviewPlan,
    Ladder,
    PlanItem,
    Speaker,
    TranscriptSegment,
    TurnEvaluation,
)
from interview_agent.core.sidecars import AnswerScorer
from interview_agent.prompts import PROMPT_VERSION, render
from interview_agent.providers.base import LLMMessage, LLMProvider, LLMRequest

log = structlog.get_logger(__name__)

Choice = Literal["follow_up", "new_topic"]
STATE_VERSION = 1


@dataclass
class CurrentQuestion:
    ladder_id: UUID
    topic_id: UUID
    topic_name: str
    title: str
    question: str
    level: int
    kind: Literal["seed", "follow_up"] = "seed"
    answer_guide: str | None = None
    references: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ladder_id": str(self.ladder_id),
            "topic_id": str(self.topic_id),
            "topic_name": self.topic_name,
            "title": self.title,
            "question": self.question,
            "level": self.level,
            "kind": self.kind,
            "answer_guide": self.answer_guide,
            "references": list(self.references),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CurrentQuestion:
        return cls(
            ladder_id=UUID(data["ladder_id"]),
            topic_id=UUID(data["topic_id"]),
            topic_name=data["topic_name"],
            title=data["title"],
            question=data["question"],
            level=int(data.get("level", 1)),
            kind=data.get("kind", "seed"),
            answer_guide=data.get("answer_guide"),
            references=list(data.get("references") or []),
        )


@dataclass
class Exchange:
    question: CurrentQuestion
    answer: str | None = None
    composite: float | None = None
    action: str | None = None
    at_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "question": self.question.to_dict(),
            "answer": self.answer,
            "composite": self.composite,
            "action": self.action,
            "at_ms": self.at_ms,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Exchange:
        return cls(
            question=CurrentQuestion.from_dict(data["question"]),
            answer=data.get("answer"),
            composite=data.get("composite"),
            action=data.get("action"),
            at_ms=int(data.get("at_ms", 0)),
        )


class CopilotSession:
    """Pure logic over a plan and a JSON state; the API persists the state."""

    def __init__(
        self,
        plan: InterviewPlan,
        band: ExperienceBand,
        llm: LLMProvider,
        *,
        state: dict[str, Any] | None = None,
        settings: Settings | None = None,
        clock: Any = None,
    ) -> None:
        self.plan = plan
        self.band = band
        self.llm = llm
        self.settings = settings or get_settings()
        self.scorer = AnswerScorer(llm, self.settings.llm_sidecar_model)
        self._clock = clock or time.monotonic
        data = state or {}
        self.started_at = float(data.get("started_at") or self._clock())
        self.asked: list[str] = list(data.get("asked") or [])
        self.history: list[Exchange] = [Exchange.from_dict(e) for e in data.get("history") or []]
        self.current: CurrentQuestion | None = (
            CurrentQuestion.from_dict(data["current"]) if data.get("current") else None
        )
        self.level_by_ladder: dict[str, int] = dict(data.get("level_by_ladder") or {})

    # ---- state ------------------------------------------------------------------------
    def to_state(self) -> dict[str, Any]:
        return {
            "version": STATE_VERSION,
            "started_at": self.started_at,
            "asked": list(self.asked),
            "history": [e.to_dict() for e in self.history],
            "current": self.current.to_dict() if self.current else None,
            "level_by_ladder": dict(self.level_by_ladder),
        }

    def now_ms(self) -> int:
        return int((self._clock() - self.started_at) * 1000)

    @property
    def awaiting_answer(self) -> bool:
        return self.current is not None and (
            not self.history
            or self.history[-1].question.question != self.current.question
            or self.history[-1].answer is None
        )

    # ---- lookups ------------------------------------------------------------------------
    def _item(self, topic_id: UUID) -> PlanItem | None:
        return next((i for i in self.plan.items if i.topic_id == topic_id), None)

    def _ladder(self, ladder_id: UUID) -> tuple[PlanItem, Ladder] | None:
        for item in self.plan.items:
            for ladder in item.ladders:
                if ladder.id == ladder_id:
                    return item, ladder
        return None

    def asked_in_topic(self, topic_id: UUID) -> int:
        item = self._item(topic_id)
        if item is None:
            return 0
        return sum(1 for ladder in item.ladders if str(ladder.id) in self.asked)

    def _unasked(self, item: PlanItem) -> Ladder | None:
        return next((lad for lad in item.ladders if str(lad.id) not in self.asked), None)

    # ---- choosing the next question ------------------------------------------------------
    def _seed(self, item: PlanItem, ladder: Ladder) -> CurrentQuestion:
        level = self.level_by_ladder.get(str(ladder.id), ladder.starting_level)
        return CurrentQuestion(
            ladder_id=ladder.id,
            topic_id=item.topic_id,
            topic_name=item.topic_name,
            title=ladder.title,
            question=ladder.seed_question,
            level=level,
            kind="seed",
            answer_guide=ladder.answer_guide,
            references=list(ladder.references),
        )

    def new_topic(self, topic_id: UUID | None = None) -> CurrentQuestion | None:
        """The first unasked question of ``topic_id``, else of the next topic in plan order
        that still has one; None when the curated list is exhausted."""
        ordered = sorted(self.plan.items, key=lambda i: i.order)
        candidates: list[PlanItem] = []
        if topic_id is not None:
            chosen = self._item(topic_id)
            if chosen is not None:
                candidates.append(chosen)
        current_topic = self.current.topic_id if self.current else None
        candidates.extend(i for i in ordered if i.topic_id != current_topic)
        candidates.extend(i for i in ordered if i.topic_id == current_topic)
        for item in candidates:
            ladder = self._unasked(item)
            if ladder is not None:
                question = self._seed(item, ladder)
                self._set_current(question)
                return question
        return None

    async def follow_up(self) -> CurrentQuestion | None:
        """One follow-up on the current topic, steered by the last score (climb / hold / pivot)."""
        if self.current is None:
            return None
        found = self._ladder(self.current.ladder_id)
        if found is None:
            return None
        item, ladder = found
        last = self.history[-1] if self.history else None
        answered = last is not None and last.answer and last.question.ladder_id == ladder.id
        action = (last.action if answered and last else None) or LadderAction.HOLD.value
        level = self.current.level
        if action == LadderAction.CLIMB.value:
            level = min(ladder.max_level, level + 1)
            instruction = (
                "The answer was strong. Go one level deeper on the same point: ask about "
                "trade-offs, failure modes, scale or what they would change now."
            )
        elif action == LadderAction.PIVOT.value:
            level = max(1, level - 1)
            instruction = (
                "The answer was weak or vague. Stay on the topic but make it concrete and easier: "
                "ask for one specific example, number or decision they personally made."
            )
        else:
            instruction = (
                "The answer was partial. Take a different angle on the same point and ask for "
                "the part they did not cover."
            )
        angle = ""
        if ladder.context:
            angle = f" (resume claim: {ladder.context[:160]})"
        system = render(
            "copilot_follow_up",
            band=self.band,
            question=self.current.question,
            answer=(last.answer if answered and last else "") or "(no answer recorded)",
            topic=item.topic_name,
            angle_clause=angle,
            answer_guide=ladder.answer_guide or "(none)",
            instruction=instruction,
        )
        request = LLMRequest(
            model=self.settings.llm_conversation_model,
            system=system,
            messages=[LLMMessage(role="user", content="Write the next question.")],
            max_tokens=200,
            temperature=0.4,
            cache_system=False,
            metadata={
                "purpose": "copilot_follow_up",
                "prompt_version": PROMPT_VERSION,
                "topic": item.topic_name,
                "level": str(level),
                "hint": action,
            },
        )
        text = ""
        try:
            response = await self.llm.complete(request)
            text = _one_question(response.text)
        except Exception as exc:
            log.warning("copilot.follow_up_failed", error=type(exc).__name__)
        if not text:
            text = _fallback_follow_up(item.topic_name, action)
        question = CurrentQuestion(
            ladder_id=ladder.id,
            topic_id=item.topic_id,
            topic_name=item.topic_name,
            title=ladder.title,
            question=text,
            level=level,
            kind="follow_up",
            answer_guide=ladder.answer_guide,
            references=list(ladder.references),
        )
        self.level_by_ladder[str(ladder.id)] = level
        self._set_current(question)
        return question

    async def next(self, choice: Choice, topic_id: UUID | None = None) -> CurrentQuestion | None:
        if choice == "follow_up" and self.current is not None:
            return await self.follow_up()
        return self.new_topic(topic_id)

    def _set_current(self, question: CurrentQuestion) -> None:
        self.current = question
        if str(question.ladder_id) not in self.asked:
            self.asked.append(str(question.ladder_id))
        self.history.append(Exchange(question=question, at_ms=self.now_ms()))

    # ---- answers ------------------------------------------------------------------------
    async def record_answer(
        self, text: str, interview_id: UUID
    ) -> tuple[list[TranscriptSegment], TurnEvaluation | None]:
        """Score the answer to the current question and return what to persist."""
        if self.current is None:
            raise ValueError("no question has been asked yet")
        current = self.current
        now = self.now_ms()
        asked_at = self.history[-1].at_ms if self.history else now
        question_segment = TranscriptSegment(
            interview_id=interview_id,
            speaker=Speaker.AGENT,
            text=current.question,
            start_ms=asked_at,
            end_ms=asked_at,
        )
        answer_segment = TranscriptSegment(
            interview_id=interview_id,
            speaker=Speaker.CANDIDATE,
            text=text.strip(),
            start_ms=max(asked_at + 1, now - 1),
            end_ms=max(asked_at + 2, now),
        )
        score: AnswerScore | None = None
        try:
            score = await self.scorer.run(
                question=current.question,
                answer=text,
                topic=current.topic_name,
                level=min(current.level, 4),
                band=self.band,
            )
        except Exception as exc:
            log.warning("copilot.score_failed", error=type(exc).__name__)
        evaluation: TurnEvaluation | None = None
        if score is not None:
            evaluation = TurnEvaluation(
                interview_id=interview_id,
                segment_id=answer_segment.id,
                topic_id=current.topic_id,
                ladder_id=current.ladder_id,
                level=current.level,
                correctness=score.correctness,
                depth=score.depth,
                specificity=score.specificity,
                hedging=score.hedging,
                needs_clarification=score.needs_clarification,
                evidence_quote=score.evidence_quote[:400],
                notes=score.notes or None,
                action=ladder_action(score.composite),
            )
        exchange = self.history[-1] if self.history and self.history[-1].answer is None else None
        if exchange is None or exchange.question.question != current.question:
            exchange = Exchange(question=current, at_ms=asked_at)
            self.history.append(exchange)
        exchange.answer = text.strip()
        exchange.composite = round(score.composite, 3) if score else None
        exchange.action = evaluation.action.value if evaluation else None
        return [question_segment, answer_segment], evaluation


def _one_question(text: str) -> str:
    """Keep the first sentence that ends in a question mark, or the whole text trimmed."""
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return ""
    if "?" in cleaned:
        return cleaned[: cleaned.index("?") + 1].strip().lstrip("-*0123456789. ")
    return cleaned[:300]


def _fallback_follow_up(topic: str, action: str) -> str:
    if action == LadderAction.CLIMB.value:
        return f"Staying with {topic}: what would you change about that approach today, and why?"
    if action == LadderAction.PIVOT.value:
        return f"Can you give one concrete example from {topic}: what exactly did you do yourself?"
    return f"On {topic}, what part of that did you not cover yet, and how did it work in practice?"
