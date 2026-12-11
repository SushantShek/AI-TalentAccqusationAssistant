"""Topic planner (design doc section 7).

Merges the role's topic sheet with the resume claims, allocates the questioning budget,
orders the topics so the conversation opens on ground the candidate knows, writes one or
two ladders per topic with band-appropriate seed questions, and re-plans from the minutes
left after each topic closes.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import structlog
from pydantic import BaseModel, Field

from interview_agent.config import Settings, get_settings
from interview_agent.core.levels import (
    BAND_PROFILES,
    ExperienceBand,
    band_mismatch,
    band_profile,
    ladder_minutes,
)
from interview_agent.core.matching import (
    DEFAULT_MATCH_THRESHOLD,
    LexicalTopicMatcher,
    TopicMatcher,
    jaccard,
    tokenize,
)
from interview_agent.core.models import (
    CopilotQuestionOutput,
    CopilotQuestionSet,
    InterviewPlan,
    Ladder,
    PlanItem,
    Requisition,
    ResumeClaim,
    ResumeProfile,
    Topic,
    TopicOrigin,
    TopicSheet,
)
from interview_agent.prompts import PROMPT_VERSION, render
from interview_agent.providers.base import LLMMessage, LLMProvider, LLMRequest

log = structlog.get_logger(__name__)

MIN_TOPIC_MINUTES = 3.0
RESUME_ONLY_TOPIC_MINUTES = 4.0
RESUME_ONLY_MAX_TOPICS = 4
# Copilot format: every resume claim becomes a topic the interviewer may pick; untimed.
COPILOT_MAX_TOPICS = 12
COPILOT_TOPIC_MINUTES = 6.0
#: Below this the two-ladder split is not worth it; one ladder keeps the topic coherent.
TWO_LADDER_MIN_MINUTES = 9.0


class SeedLadderOutput(BaseModel):
    title: str = Field(description="Short title for the angle this line of questioning takes")
    seed_question: str = Field(description="Opening question pitched at the band's starting depth")
    next_band_probe: str | None = Field(
        default=None, description="One question written for the band above"
    )


class SeedQuestionSet(BaseModel):
    """Structured output of the seed-question call, one per topic."""

    ladders: list[SeedLadderOutput] = Field(default_factory=list)


@dataclass
class _Draft:
    topic: Topic
    origin: TopicOrigin
    claims: list[tuple[ResumeClaim, float]] = field(default_factory=list)
    minutes: float = 0.0
    excluded: bool = False
    cut_for_time: bool = False

    @property
    def strength(self) -> float:
        return max((s for _, s in self.claims), default=0.0)

    @property
    def claim_ids(self) -> list[UUID]:
        return [c.id for c, _ in self.claims]

    @property
    def best_claim(self) -> ResumeClaim | None:
        if not self.claims:
            return None
        return max(self.claims, key=lambda cs: cs[1])[0]


def _round_half(x: float) -> float:
    return math.floor(x * 2 + 1e-9) / 2


def _ladder_count(topic: Topic, minutes: float) -> int:
    if minutes < TWO_LADDER_MIN_MINUTES:
        return 1
    return 2 if topic.weight >= 4 and topic.target_depth >= 3 else 1


class TopicPlanner:
    """Implements :class:`interview_agent.core.interfaces.Planner`."""

    def __init__(
        self,
        *,
        matcher: TopicMatcher | None = None,
        settings: Settings | None = None,
        match_threshold: float = DEFAULT_MATCH_THRESHOLD,
    ) -> None:
        self._matcher = matcher or LexicalTopicMatcher()
        self._settings = settings or get_settings()
        self._threshold = match_threshold

    # ------------------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------------------
    async def generate_plan(
        self,
        *,
        interview_id: UUID,
        requisition: Requisition,
        sheet: TopicSheet,
        resume: ResumeProfile,
        llm: LLMProvider,
        minutes_total: float = 50.0,
    ) -> InterviewPlan:
        band = requisition.band
        questioning = self.questioning_minutes(minutes_total)
        drafts = self.merge(sheet.topics, resume.claims, band=band)
        self.allocate(drafts, questioning)
        ordered = self.order(drafts)

        items: list[PlanItem] = []
        for order, draft in enumerate(ordered):
            ladders = await self._ladders_for(draft, band=band, llm=llm, resume=resume)
            items.append(
                PlanItem(
                    topic_id=draft.topic.id,
                    topic_name=draft.topic.name,
                    origin=draft.origin,
                    must_cover=draft.topic.must_cover,
                    weight=draft.topic.weight,
                    target_depth=draft.topic.target_depth,
                    minutes=draft.minutes,
                    order=order,
                    ladders=ladders,
                    resume_claim_ids=draft.claim_ids,
                    excluded=draft.excluded,
                    cut_for_time=draft.cut_for_time,
                )
            )
        plan = InterviewPlan(
            interview_id=interview_id,
            band=band,
            minutes_total=minutes_total,
            minutes_questioning=questioning,
            items=items,
            band_mismatch_note=band_mismatch(resume.stated_years, band),
            generated_by=f"planner@{PROMPT_VERSION}",
        )
        log.info(
            "plan.generated",
            interview_id=str(interview_id),
            topics=len(items),
            both=sum(1 for i in items if i.origin is TopicOrigin.BOTH),
            resume_only=sum(1 for i in items if i.origin is TopicOrigin.RESUME),
            minutes=sum(i.minutes for i in items if not i.excluded),
        )
        return plan

    async def generate_copilot_plan(
        self,
        *,
        interview_id: UUID,
        requisition: Requisition,
        sheet: TopicSheet | None,
        resume: ResumeProfile,
        llm: LLMProvider,
        questions_per_topic: int = 2,
        max_topics: int = COPILOT_MAX_TOPICS,
    ) -> InterviewPlan:
        """The curated question list for a human interviewer (``copilot`` format).

        Every topic comes from a resume claim (the sheet only fills in when the resume gave
        nothing), each topic gets ``questions_per_topic`` curated questions with an answer
        guide and references, and nothing is cut for time: the interviewer chooses what to
        ask. The result is an ordinary :class:`InterviewPlan`, so the plan view, the grading
        fan-out and the report work unchanged.
        """
        band = requisition.band
        claims = [c for c in resume.claims if c.kind != "role"]
        drafts = self._all_resume_drafts(claims, band=band)
        if not drafts and sheet is not None:
            drafts = [_Draft(topic=t, origin=TopicOrigin.SHEET) for t in sheet.topics]
        drafts = drafts[:max_topics]
        items: list[PlanItem] = []
        for order, draft in enumerate(drafts):
            draft.minutes = COPILOT_TOPIC_MINUTES
            ladders = await self._copilot_ladders(
                draft, band=band, llm=llm, count=questions_per_topic
            )
            items.append(
                PlanItem(
                    topic_id=draft.topic.id,
                    topic_name=draft.topic.name,
                    origin=draft.origin,
                    must_cover=False,
                    weight=draft.topic.weight,
                    target_depth=draft.topic.target_depth,
                    minutes=draft.minutes,
                    order=order,
                    ladders=ladders,
                    resume_claim_ids=[c.id for c, _ in draft.claims],
                )
            )
        minutes_total = max(10.0, COPILOT_TOPIC_MINUTES * len(items))
        log.info(
            "copilot.plan_generated",
            interview_id=str(interview_id),
            topics=len(items),
            questions=sum(len(i.ladders) for i in items),
        )
        return InterviewPlan(
            interview_id=interview_id,
            band=band,
            minutes_total=minutes_total,
            minutes_questioning=minutes_total,
            items=items,
            generated_by="copilot",
        )

    def _all_resume_drafts(
        self, claims: list[ResumeClaim], *, band: ExperienceBand
    ) -> list[_Draft]:
        """Like ``merge`` with no sheet and no cap: one topic per distinct claim cluster."""
        drafts: list[_Draft] = []
        profile = band_profile(band)
        kind_rank = {"project": 0, "skill": 1, "achievement": 2}
        for claim in sorted(claims, key=lambda c: (kind_rank.get(c.kind, 3), -(c.years or 0))):
            tokens = tokenize(claim.text + " " + " ".join(claim.technologies))
            if not tokens:
                continue
            for draft in drafts:
                existing = tokenize(draft.topic.name + " " + " ".join(draft.topic.subtopics))
                if jaccard(tokens, existing) >= 0.4:
                    draft.claims.append((claim, 0.0))
                    break
            else:
                name = claim.text.strip().rstrip(".")
                if len(name) > 60:
                    name = ", ".join(claim.technologies[:3]) or name[:57].rstrip() + "..."
                drafts.append(
                    _Draft(
                        topic=Topic(
                            name=name,
                            subtopics=list(dict.fromkeys(claim.technologies))[:6],
                            weight=2,
                            must_cover=False,
                            target_depth=min(4, profile.starting_level + 1),
                            band_notes="resume claim: verify it",
                        ),
                        origin=TopicOrigin.RESUME,
                        claims=[(claim, 0.0)],
                    )
                )
        return drafts

    async def _copilot_ladders(
        self, draft: _Draft, *, band: ExperienceBand, llm: LLMProvider, count: int
    ) -> list[Ladder]:
        topic = draft.topic
        profile = band_profile(band)
        context = self._resume_context(draft)
        fallbacks = self.template_ladders(topic, band=band, count=count, context=context)
        generated: list[CopilotQuestionOutput] = []
        try:
            system = render(
                "copilot_questions",
                band=band,
                topic=topic.name,
                subtopics=", ".join(topic.subtopics) or "(none listed)",
                resume_context=context or "(no resume context)",
                count=count,
            )
            request = LLMRequest(
                model=self._settings.llm_conversation_model,
                system=system,
                messages=[
                    LLMMessage(
                        role="user",
                        content=f"Write {count} question(s) for the topic: {topic.name}.",
                    )
                ],
                max_tokens=1500,
                temperature=0.4,
                cache_system=False,
                metadata={
                    "purpose": "copilot_questions",
                    "prompt_version": PROMPT_VERSION,
                    "topic": topic.name,
                    "band": band.value,
                },
            )
            generated = (await llm.structured(request, CopilotQuestionSet)).questions[:count]
        except Exception as exc:  # pragma: no cover - provider failure is not a planning failure
            log.warning("copilot.questions_failed", topic=topic.name, error=type(exc).__name__)
        ladders: list[Ladder] = []
        for i in range(count):
            fallback = fallbacks[min(i, len(fallbacks) - 1)]
            candidate = generated[i] if i < len(generated) else None
            question = fallback.seed_question
            title = fallback.title
            guide: str | None = None
            references: list[str] = []
            if candidate is not None and _usable_question(candidate.question):
                question = candidate.question.strip()
                if _usable_text(candidate.title):
                    title = candidate.title.strip()
                guide = candidate.answer_guide.strip() or None
                references = [r.strip() for r in candidate.references if r and r.strip()][:5]
            ladders.append(
                Ladder(
                    topic_id=topic.id,
                    title=title,
                    starting_level=profile.starting_level,
                    max_level=4,
                    seed_question=question,
                    context=context or None,
                    minutes=COPILOT_TOPIC_MINUTES / max(1, count),
                    next_band_probe=None,
                    answer_guide=guide,
                    references=references,
                )
            )
        return ladders

    def replan(self, plan: InterviewPlan, *, item_index: int, minutes_left: float) -> InterviewPlan:
        """Re-fit the items from ``item_index`` onward into ``minutes_left``.

        Drops optional topics first, then shortens ladders, and never drops a must-cover
        topic without recording that it was cut for time.
        """
        active = plan.active_items
        done, future = active[:item_index], active[item_index:]
        future = [item.model_copy(deep=True) for item in future]
        budget = max(0.0, minutes_left)

        def needed() -> float:
            return sum(i.minutes for i in future if not i.excluded)

        # 1. Drop optional (non must-cover, unpinned) topics, lowest weight and latest first.
        optional = sorted(
            (i for i in future if not i.must_cover and not i.pinned and not i.excluded),
            key=lambda i: (i.weight, -i.order),
        )
        for item in optional:
            if needed() <= budget:
                break
            item.excluded = True
            item.cut_for_time = True

        # 2. Shorten ladders: second ladder goes first, then every ladder's minutes.
        if needed() > budget:
            for item in sorted(future, key=lambda i: i.weight):
                if needed() <= budget:
                    break
                if item.excluded or len(item.ladders) < 2:
                    continue
                item.ladders = item.ladders[:1]
                item.minutes = max(MIN_TOPIC_MINUTES, _round_half(item.minutes / 2))
                item.ladders[0].minutes = item.minutes
        if needed() > budget and needed() > 0:
            remaining = [i for i in future if not i.excluded]
            scale = budget / needed()
            for item in remaining:
                item.minutes = max(MIN_TOPIC_MINUTES, _round_half(item.minutes * scale))
                for ladder in item.ladders:
                    ladder.minutes = max(1.0, _round_half(item.minutes / max(1, len(item.ladders))))

        # 3. Still over budget: must-cover topics have to go, but only with the record kept.
        if needed() > budget:
            for item in sorted(future, key=lambda i: (i.pinned, i.weight, -i.order)):
                if needed() <= budget:
                    break
                if item.excluded:
                    continue
                item.excluded = True
                item.cut_for_time = True

        excluded_before = [i for i in plan.items if i.excluded]
        new_items = [*done, *future, *excluded_before]
        new_plan = plan.model_copy(
            update={
                "id": uuid4(),
                "version": plan.version + 1,
                "items": new_items,
                "generated_by": f"planner.replan@{PROMPT_VERSION}",
            }
        )
        log.info(
            "plan.replanned",
            interview_id=str(plan.interview_id),
            version=new_plan.version,
            minutes_left=budget,
            dropped=sum(1 for i in future if i.excluded),
        )
        return new_plan

    # ------------------------------------------------------------------------------
    # Steps (public so tests can exercise them separately)
    # ------------------------------------------------------------------------------
    def questioning_minutes(self, minutes_total: float) -> float:
        s = self._settings
        fixed = (
            s.interview_minutes_opening + s.interview_minutes_id_check + s.interview_minutes_closing
        )
        return max(10.0, minutes_total - fixed)

    def merge(
        self, topics: list[Topic], claims: list[ResumeClaim], *, band: ExperienceBand
    ) -> list[_Draft]:
        drafts = [_Draft(topic=t, origin=TopicOrigin.SHEET) for t in topics]
        matched_claims: set[UUID] = set()
        for claim in claims:
            best: tuple[_Draft | None, float] = (None, 0.0)
            for draft in drafts:
                score = self._matcher.score(claim, draft.topic)
                if score >= self._threshold and score > best[1]:
                    best = (draft, score)
            if best[0] is not None:
                best[0].claims.append((claim, best[1]))
                best[0].origin = TopicOrigin.BOTH
                matched_claims.add(claim.id)

        profile = band_profile(band)
        unmatched = [c for c in claims if c.id not in matched_claims and c.kind != "role"]
        kind_rank = {"project": 0, "skill": 1, "achievement": 2}
        unmatched.sort(key=lambda c: (kind_rank.get(c.kind, 3), -(c.years or 0), len(c.text)))
        resume_only: list[_Draft] = []
        for claim in unmatched:
            tokens = tokenize(claim.text + " " + " ".join(claim.technologies))
            if not tokens:
                continue
            merged = False
            for draft in resume_only:
                existing = tokenize(draft.topic.name + " " + " ".join(draft.topic.subtopics))
                if jaccard(tokens, existing) >= 0.4:
                    draft.claims.append((claim, 0.0))
                    merged = True
                    break
            if merged:
                continue
            name = claim.text.strip().rstrip(".")
            if len(name) > 60:
                name = ", ".join(claim.technologies[:3]) or name[:57].rstrip() + "..."
            topic = Topic(
                name=name,
                subtopics=list(dict.fromkeys(claim.technologies))[:6],
                weight=2,
                must_cover=False,
                target_depth=min(4, profile.starting_level + 1),
                band_notes="resume-only: verify the claim",
            )
            resume_only.append(
                _Draft(topic=topic, origin=TopicOrigin.RESUME, claims=[(claim, 0.0)])
            )
        return [*drafts, *resume_only[:RESUME_ONLY_MAX_TOPICS]]

    def allocate(self, drafts: list[_Draft], questioning_minutes: float) -> None:
        """Must-cover first in proportion to weight; then optional and resume-only."""
        share = self._settings.resume_only_budget_share
        resume_only = [d for d in drafts if d.origin is TopicOrigin.RESUME]
        sheet = [d for d in drafts if d.origin is not TopicOrigin.RESUME]
        resume_cap = share * questioning_minutes
        max_resume_topics = int(resume_cap // RESUME_ONLY_TOPIC_MINUTES)
        for i, d in enumerate(resume_only):
            if i < max_resume_topics:
                d.minutes = RESUME_ONLY_TOPIC_MINUTES
            else:
                d.excluded = True
                d.cut_for_time = True
        resume_used = sum(d.minutes for d in resume_only if not d.excluded)
        sheet_budget = max(0.0, questioning_minutes - resume_used)

        def desired(d: _Draft) -> float:
            t = d.topic
            ladders = 2 if t.weight >= 4 and t.target_depth >= 3 else 1
            return ladders * ladder_minutes(t.weight)

        must = [d for d in sheet if d.topic.must_cover]
        optional = [d for d in sheet if not d.topic.must_cover]
        must_weight = sum(d.topic.weight for d in must) or 1
        for d in must:
            d.minutes = min(desired(d), sheet_budget * d.topic.weight / must_weight)
        left = sheet_budget - sum(d.minutes for d in must)
        if optional and left > 0:
            opt_weight = sum(d.topic.weight for d in optional) or 1
            for d in optional:
                d.minutes = min(desired(d), left * d.topic.weight / opt_weight)
            left -= sum(d.minutes for d in optional)
        # Any slack goes back to the must-cover topics, up to what they could use.
        for d in sorted(must, key=lambda x: -x.topic.weight):
            if left <= 0:
                break
            room = desired(d) - d.minutes
            if room > 0:
                add = min(room, left)
                d.minutes += add
                left -= add
        for d in sheet:
            d.minutes = _round_half(d.minutes)
            if d.minutes < MIN_TOPIC_MINUTES:
                if d.topic.must_cover and sheet_budget >= MIN_TOPIC_MINUTES:
                    d.minutes = MIN_TOPIC_MINUTES
                else:
                    d.minutes = 0.0
                    d.excluded = True
                    d.cut_for_time = True
        # Guard: must-cover minimums may overshoot the budget; cut the lightest, recorded.
        while sum(d.minutes for d in sheet if not d.excluded) > sheet_budget + 0.5:
            victims = [d for d in sheet if not d.excluded]
            if not victims:
                break
            victim = min(victims, key=lambda d: (d.topic.must_cover, d.topic.weight))
            if victim.minutes > MIN_TOPIC_MINUTES:
                victim.minutes = _round_half(max(MIN_TOPIC_MINUTES, victim.minutes - 0.5))
            else:
                victim.excluded = True
                victim.cut_for_time = True
                victim.minutes = 0.0

    def order(self, drafts: list[_Draft]) -> list[_Draft]:
        """Open on the strongest matched claim; interleave must-covers with resume-only."""
        active = [d for d in drafts if not d.excluded]
        excluded = [d for d in drafts if d.excluded]
        opener: _Draft | None = None
        both = [d for d in active if d.origin is TopicOrigin.BOTH]
        if both:
            opener = max(both, key=lambda d: (d.strength, d.topic.weight))
        rest = [d for d in active if d is not opener]
        must = sorted(
            (d for d in rest if d.topic.must_cover),
            key=lambda d: (-d.topic.weight, d.origin is not TopicOrigin.BOTH, d.topic.name),
        )
        resume_only = sorted(
            (d for d in rest if d.origin is TopicOrigin.RESUME), key=lambda d: -d.minutes
        )
        optional = sorted(
            (d for d in rest if not d.topic.must_cover and d.origin is not TopicOrigin.RESUME),
            key=lambda d: -d.topic.weight,
        )
        ordered: list[_Draft] = [opener] if opener else []
        # Pattern: two must-covers, one resume-only verification, repeat.
        while must or resume_only:
            for _ in range(2):
                if must:
                    ordered.append(must.pop(0))
            if resume_only:
                ordered.append(resume_only.pop(0))
        ordered.extend(optional)
        return [*ordered, *excluded]

    # ------------------------------------------------------------------------------
    # Ladders and seed questions
    # ------------------------------------------------------------------------------
    async def _ladders_for(
        self, draft: _Draft, *, band: ExperienceBand, llm: LLMProvider, resume: ResumeProfile
    ) -> list[Ladder]:
        topic = draft.topic
        profile = band_profile(band)
        count = _ladder_count(topic, draft.minutes) if not draft.excluded else 1
        per_ladder = _round_half(draft.minutes / count) if draft.minutes else ladder_minutes(2)
        per_ladder = min(per_ladder, ladder_minutes(topic.weight))
        context = self._resume_context(draft)
        fallbacks = self.template_ladders(topic, band=band, count=count, context=context)
        generated: list[SeedLadderOutput] = []
        try:
            generated = await self._seed_questions(
                topic, band=band, count=count, context=context, llm=llm
            )
        except Exception as exc:  # pragma: no cover - provider failure is not a planning failure
            log.warning("plan.seed_questions_failed", topic=topic.name, error=type(exc).__name__)

        ladders: list[Ladder] = []
        max_level = (
            4 if topic.target_depth >= 3 else max(topic.target_depth, profile.starting_level)
        )
        for i in range(count):
            candidate = generated[i] if i < len(generated) else None
            fallback = fallbacks[i]
            title = fallback.title
            question = fallback.seed_question
            probe = fallback.next_band_probe
            if candidate is not None and _usable_question(candidate.seed_question):
                question = candidate.seed_question.strip()
                if _usable_text(candidate.title):
                    title = candidate.title.strip()
                if candidate.next_band_probe and _usable_question(candidate.next_band_probe):
                    probe = candidate.next_band_probe.strip()
            if profile.next_band is None:
                probe = None
            ladders.append(
                Ladder(
                    topic_id=topic.id,
                    title=title,
                    starting_level=profile.starting_level,
                    max_level=max(profile.starting_level, max_level),
                    seed_question=question,
                    context=context or None,
                    minutes=per_ladder,
                    next_band_probe=probe,
                )
            )
        return ladders

    @staticmethod
    def _resume_context(draft: _Draft) -> str:
        claims = sorted(draft.claims, key=lambda cs: -cs[1])[:3]
        parts = []
        for claim, _ in claims:
            # Quote the normalised claim, never the raw resume sentence (which reads oddly
            # after "You mention ..." and may carry PII).
            text = (claim.text or claim.evidence).strip().rstrip(".")
            if text:
                parts.append(text)
        return " ".join(parts).strip()

    async def _seed_questions(
        self,
        topic: Topic,
        *,
        band: ExperienceBand,
        count: int,
        context: str,
        llm: LLMProvider,
    ) -> list[SeedLadderOutput]:
        system = render(
            "seed_questions",
            band=band,
            topic=topic.name,
            subtopics=", ".join(topic.subtopics) or "(none listed)",
            band_notes=topic.band_notes or "(none)",
            resume_context=context or "(no resume context)",
            ladder_count=count,
        )
        request = LLMRequest(
            model=self._settings.llm_conversation_model,
            system=system,
            messages=[
                LLMMessage(
                    role="user",
                    content=f"Write {count} line(s) of questioning for the topic: {topic.name}.",
                )
            ],
            max_tokens=800,
            temperature=0.5,
            cache_system=False,
            metadata={
                "purpose": "seed_questions",
                "prompt_version": PROMPT_VERSION,
                "topic": topic.name,
                "subtopics": ";".join(topic.subtopics),
                "ladder_count": str(count),
                "band": band.value,
            },
        )
        result = await llm.structured(request, SeedQuestionSet)
        return result.ladders[:count]

    @staticmethod
    def template_ladders(
        topic: Topic, *, band: ExperienceBand, count: int, context: str = ""
    ) -> list[SeedLadderOutput]:
        """Deterministic, band-appropriate seed questions used when the model output is thin."""
        profile = band_profile(band)
        nxt = BAND_PROFILES[profile.next_band] if profile.next_band else None
        subs = topic.subtopics or [topic.name]
        out: list[SeedLadderOutput] = []
        for i in range(count):
            sub = subs[i % len(subs)]
            if profile.starting_level <= 1:
                if i == 0 and context:
                    q = (
                        f"You mention {_short(context)} in your background. Could you describe "
                        f"what {sub} means in that context and how you have used it?"
                    )
                else:
                    q = (
                        f"Could you explain what {sub} means in the context of {topic.name}, "
                        "and where it matters most in day-to-day work?"
                    )
            elif i == 0 and context:
                q = (
                    f"You mention {_short(context)}. How did {sub} come up in that work, "
                    "and how did you approach it?"
                )
            else:
                q = (
                    f"How would you approach {sub} on a typical {topic.name} problem, "
                    "and why would you do it that way?"
                )
            probe = None
            if nxt is not None:
                probe = (
                    f"Suppose you were setting the direction on {topic.name} for several teams "
                    f"rather than one: how would your approach to {sub} change, and what would "
                    "you refuse to compromise on?"
                )
            out.append(
                SeedLadderOutput(
                    title=f"{topic.name}: {sub}"
                    if sub != topic.name
                    else f"{topic.name}: in practice",
                    seed_question=q,
                    next_band_probe=probe,
                )
            )
        return out


def _short(text: str, limit: int = 90) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text.rstrip(".")
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:.") + "..."


def _usable_text(text: str | None) -> bool:
    if not text:
        return False
    t = text.strip()
    return len(t) >= 3 and not t.lower().startswith("mock ")


_IMPERATIVE_QUESTION = re.compile(
    r"^(?:walk me through|talk me through|take me through|tell me|describe|explain|"
    r"could you|can you|would you|give me|suppose|imagine|say you|think of|picture)\b",
    re.IGNORECASE,
)


def _usable_question(text: str | None) -> bool:
    """A generated question is kept when it ends in a question mark or opens as an
    interviewer's ask ("Walk me through...", "Describe..."); otherwise the template is used."""
    if not _usable_text(text):
        return False
    t = (text or "").strip()
    return len(t) >= 15 and ("?" in t or bool(_IMPERATIVE_QUESTION.match(t)))
