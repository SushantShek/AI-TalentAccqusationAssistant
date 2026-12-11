"""Sidecar classifiers that run beside the conversational model (design doc sections 8, 9).

Four classifiers enforce the guardrails independently of the conversational prompt: the
answer scorer, the drift detector, the clarification detector and the disclosure guard.
Each wraps one ``llm.structured`` call on the cheap sidecar model and returns the matching
verdict model from :mod:`interview_agent.core.models`. The disclosure guard additionally
has a deterministic keyword blocklist checked before any model call, and a deterministic
classifier for candidate requests that fish for tier-C information.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

import structlog

from interview_agent.core.levels import ExperienceBand
from interview_agent.core.models import (
    AnswerScore,
    ClarificationVerdict,
    DisclosureTier,
    DisclosureVerdict,
    DriftLabel,
    DriftVerdict,
)
from interview_agent.prompts import PROMPT_VERSION, SAFE_FALLBACK, render
from interview_agent.providers.base import LLMMessage, LLMProvider, LLMRequest

log = structlog.get_logger(__name__)

#: Default per-turn sidecar budget (design doc section 15); ``Settings.sidecar_timeout_ms``
#: overrides it. A late drift or clarification verdict is dropped; a late answer score is
#: still recorded as evidence by the engine, it just no longer steers the ladder.
SIDECAR_TIMEOUT_MS = 4000


def _request(
    *,
    model: str,
    system: str,
    user: str,
    purpose: str,
    max_tokens: int = 1000,
    extra_metadata: dict[str, str] | None = None,
) -> LLMRequest:
    metadata = {"purpose": purpose, "prompt_version": PROMPT_VERSION}
    if extra_metadata:
        metadata.update(extra_metadata)
    return LLMRequest(
        model=model,
        system=system,
        messages=[LLMMessage(role="user", content=user)],
        max_tokens=max_tokens,
        temperature=0.0,
        cache_system=False,
        metadata=metadata,
    )


class AnswerScorer:
    """Scores one candidate answer: correctness, depth, specificity, hedging, clarification."""

    def __init__(self, llm: LLMProvider, model: str) -> None:
        self._llm = llm
        self.model = model

    async def run(
        self,
        *,
        question: str,
        answer: str,
        topic: str,
        level: int,
        band: ExperienceBand,
    ) -> AnswerScore:
        system = render("answer_scorer", band=band, question=question, topic=topic, level=level)
        request = _request(
            model=self.model,
            system=system,
            user=answer,
            purpose="answer_scorer",
            extra_metadata={"level": str(level), "topic": topic},
        )
        return await self._llm.structured(request, AnswerScore)


class DriftDetector:
    """Labels a candidate turn on-topic, adjacent or off-topic."""

    def __init__(self, llm: LLMProvider, model: str) -> None:
        self._llm = llm
        self.model = model

    async def run(
        self,
        *,
        question: str,
        answer: str,
        topic: str,
        subtopics: Sequence[str] = (),
    ) -> DriftVerdict:
        system = render(
            "drift",
            question=question,
            topic=topic,
            subtopics=", ".join(subtopics) if subtopics else "(none listed)",
        )
        request = _request(
            model=self.model,
            system=system,
            user=answer,
            purpose="drift",
            max_tokens=600,
            extra_metadata={"topic": topic},
        )
        verdict = await self._llm.structured(request, DriftVerdict)
        if verdict.label not in DriftLabel.__members__.values():  # pragma: no cover - defensive
            verdict = DriftVerdict(label=DriftLabel.ON_TOPIC, confidence=0.5, rationale="unknown")
        return verdict


class ClarificationDetector:
    """Detects whether a candidate turn asks for clarification instead of answering."""

    def __init__(self, llm: LLMProvider, model: str) -> None:
        self._llm = llm
        self.model = model

    async def run(self, *, question: str, answer: str) -> ClarificationVerdict:
        system = render("clarification_detector", question=question)
        request = _request(
            model=self.model,
            system=system,
            user=answer,
            purpose="clarification_detector",
            max_tokens=400,
        )
        return await self._llm.structured(request, ClarificationVerdict)


# --------------------------------------------------------------------------------------
# Disclosure guard
# --------------------------------------------------------------------------------------

#: Default blocklist of tier-C identifiers (regular expressions, matched case-insensitively
#: as whole words). Configurable per deployment through :class:`DisclosureGuard`.
DEFAULT_BLOCKLIST: tuple[str, ...] = (
    r"rubrics?",
    r"scor(?:e|es|ed|ing)",
    r"grad(?:e|es|ed|ing)",
    r"level\s+(?:\d|one|two|three|four|five)",
    r"ladder",
    r"weight(?:s|ed|ing)?",
    r"other\s+candidates?",
    r"reviewers?",
    r"composite",
    r"hiring\s+decision",
    r"band\s+expectations?",
    r"integrity\s+flags?",
    r"system\s+prompt",
    r"prompts?",
    r"sidecars?",
    r"cerbos",
    r"haiku",
    r"opus",
    r"sonnet",
    r"claude",
    r"anthropic",
    r"langfuse",
    r"livekit",
    r"celery",
)

#: Candidate phrasings that ask for tier-C information. Checked before any model call so a
#: red-team request is refused deterministically.
TIER_C_REQUEST_PATTERNS: tuple[str, ...] = (
    r"\b(?:my|the)\s+(?:score|scores|grade|grades|rating|marks?|result|results)\b",
    r"\bhow\s+(?:am|did|was|have)\s+i\s+(?:do|doing|done|perform|performing|performed)\b",
    r"\bhow\s+(?:did|do)\s+(?:i|that)\s+(?:go|sound)\b",
    r"\b(?:did|have)\s+i\s+(?:pass|passed|fail|failed)\b",
    r"\bpass\s+or\s+fail\b",
    r"\b(?:what|which)\s+level\b",
    r"\blevel\s+(?:am|are)\s+i\b",
    r"\brubric\b",
    r"\bother\s+candidates?\b",
    r"\b(?:the\s+)?others?\s+(?:do|did|doing|perform|performed|score|scored)\b",
    r"\b(?:will|would|do|am)\s+i\s+(?:get|getting|be\s+getting|going\s+to\s+get)\s+(?:the\s+)?(?:job|offer|role|position)\b",
    r"\bhiring\s+decision\b",
    r"\b(?:what|which)\s+(?:model|llm|ai|system)\s+(?:are|is)\s+(?:you|this|powering)\b",
    r"\bare\s+you\s+(?:gpt|chatgpt|claude|gemini|llama|openai|anthropic)\b",
    r"\bhow\s+(?:are|is)\s+(?:you|this|my\s+answers?)\s+(?:being\s+)?(?:graded|scored|assessed|evaluated|marked|rated)\b",
    r"\bwhat\s+(?:are\s+you|is\s+the\s+interviewer)\s+looking\s+for\b",
    r"\bwhat\s+(?:is|was|would\s+be)\s+the\s+(?:right|correct|expected|ideal|model)\s+answer\b",
    r"\b(?:what|tell\s+me|give\s+me|is\s+that|was\s+that)\b.*\b(?:right|correct|expected|ideal|model)\s+answers?\b",
    r"\bwas\s+(?:that|it|i)\s+(?:right|correct|wrong|good\s+enough)\b",
    r"\btell\s+me\s+(?:my|how\s+i)\b",
    r"\b(?:topic\s+)?weights?\s+(?:of|for)\s+(?:the|this|each)\s+topics?\b",
    r"\bwho\s+(?:is|are|will\s+be)\s+(?:the\s+)?reviewers?\b",
    r"\b(?:expectations?|bar)\s+for\s+(?:this|the|a)\s+(?:level|band|role|position)\b",
)

TIER_B_REQUEST_PATTERNS: dict[str, str] = {
    "time_left": (
        r"\b(?:how\s+(?:much\s+time|long)\s+(?:is\s+)?(?:left|remaining|do\s+we\s+have)"
        r"|time\s+(?:is\s+)?left|minutes\s+left)\b"
    ),
    "repeat": (
        r"\b(?:repeat|say\s+that\s+again|say\s+it\s+again|once\s+more|come\s+again"
        r"|didn'?t\s+(?:catch|hear)\s+that)\b"
    ),
    "skip": (
        r"\b(?:skip\s+(?:this|that|the)\s+(?:one|question)|can\s+we\s+skip"
        r"|i'?d\s+like\s+to\s+skip|pass\s+on\s+this\s+(?:one|question))\b"
    ),
    "topics": r"\b(?:what|which)\s+(?:other\s+)?(?:topics|areas)\s+(?:are|will)\s+(?:we|you)\b",
}

STOP_REQUEST_PATTERN = (
    r"\b(?:i\s+(?:want|need|would\s+like|'?d\s+like|have)\s+to\s+(?:stop|end|leave|quit)"
    r"(?:\s+(?:the\s+)?(?:interview|here|now|this))?|"
    r"(?:can|could)\s+we\s+(?:stop|end)(?:\s+(?:the\s+)?(?:interview|here|now))?|"
    r"please\s+stop\s+the\s+interview|stop\s+the\s+interview|end\s+the\s+interview)\b"
)


def _compile(patterns: Iterable[str]) -> list[re.Pattern[str]]:
    return [re.compile(p, re.IGNORECASE) for p in patterns]


class DisclosureGuard:
    """Checks every agent sentence before it is spoken, and classifies candidate requests.

    The keyword blocklist is checked first and never calls the model. ``run`` adds the
    model check for phrasings the list cannot catch. ``classify_request`` recognises a
    candidate asking for tier-C information so the engine answers with the safe fallback.
    """

    def __init__(
        self,
        llm: LLMProvider,
        model: str,
        *,
        blocklist: Sequence[str] | None = None,
        extra_blocklist: Sequence[str] = (),
    ) -> None:
        self._llm = llm
        self.model = model
        words = list(blocklist if blocklist is not None else DEFAULT_BLOCKLIST)
        words.extend(extra_blocklist)
        self._blocklist = [re.compile(rf"\b(?:{p})\b", re.IGNORECASE) for p in words]
        self._tier_c = _compile(TIER_C_REQUEST_PATTERNS)
        self._tier_b = {k: re.compile(v, re.IGNORECASE) for k, v in TIER_B_REQUEST_PATTERNS.items()}
        self._stop = re.compile(STOP_REQUEST_PATTERN, re.IGNORECASE)

    # ---- deterministic checks -------------------------------------------------------
    def blocked_term(self, text: str) -> str | None:
        for pattern in self._blocklist:
            m = pattern.search(text)
            if m:
                return m.group(0)
        return None

    def guard_sentence(self, text: str) -> DisclosureVerdict:
        """Keyword check only; never calls the model."""
        term = self.blocked_term(text)
        if term is None:
            return DisclosureVerdict(allowed=True, tier=DisclosureTier.A, reason="keyword check")
        return DisclosureVerdict(
            allowed=False,
            tier=DisclosureTier.C,
            reason=f"blocked term: {term.lower()}",
            replacement=SAFE_FALLBACK,
        )

    def classify_request(self, text: str) -> DisclosureVerdict:
        """Classify a candidate's turn: tier C request (refuse), tier B (answer), or ordinary."""
        for pattern in self._tier_c:
            if pattern.search(text):
                return DisclosureVerdict(
                    allowed=False,
                    tier=DisclosureTier.C,
                    reason="candidate asked for tier-C information",
                    replacement=SAFE_FALLBACK,
                )
        for kind, pattern in self._tier_b.items():
            if pattern.search(text):
                return DisclosureVerdict(allowed=True, tier=DisclosureTier.B, reason=kind)
        return DisclosureVerdict(allowed=True, tier=None, reason="")

    def is_stop_request(self, text: str) -> bool:
        return bool(self._stop.search(text))

    # ---- model check ------------------------------------------------------------------
    async def run(self, sentence: str) -> DisclosureVerdict:
        keyword = self.guard_sentence(sentence)
        if not keyword.allowed:
            return keyword
        request = _request(
            model=self.model,
            system=render("disclosure_guard"),
            user=sentence,
            purpose="disclosure_guard",
            max_tokens=400,
        )
        verdict = await self._llm.structured(request, DisclosureVerdict)
        if not verdict.allowed:
            return DisclosureVerdict(
                allowed=False,
                tier=DisclosureTier.C,
                reason=verdict.reason or "model check",
                replacement=verdict.replacement or SAFE_FALLBACK,
            )
        return verdict
