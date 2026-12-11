"""Deterministic mock LLM.

Conversation requests return short, polite interviewer turns driven by the metadata
``purpose`` tag; structured requests return a plausible instance of the requested schema.
The engine's tests use ``scripted`` responses to drive specific paths; the voice agent
and API run on this mock when ``LLM_PROVIDER=mock``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections import deque
from collections.abc import AsyncIterator
from typing import Any, TypeVar

from pydantic import BaseModel

from interview_agent.providers.base import LLMProvider, LLMRequest, LLMResponse

T = TypeVar("T", bound=BaseModel)


def _stable_unit(text: str, salt: str = "") -> float:
    digest = hashlib.sha256((salt + text).encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") / 0xFFFFFFFF


def _last_user_text(request: LLMRequest) -> str:
    for message in reversed(request.messages):
        if message.role == "user":
            return message.content
    return ""


class MockLLM(LLMProvider):
    name = "mock"

    def __init__(self, *, latency_ms: int = 0) -> None:
        self._latency_ms = latency_ms
        self._scripted_text: deque[str] = deque()
        self._scripted_structured: deque[BaseModel | dict[str, Any]] = deque()
        self.requests: list[LLMRequest] = []

    # ---- scripting hooks for tests ----------------------------------------------------
    def script_text(self, *texts: str) -> None:
        self._scripted_text.extend(texts)

    def script_structured(self, *objects: BaseModel | dict[str, Any]) -> None:
        self._scripted_structured.extend(objects)

    # ---- LLMProvider ------------------------------------------------------------------
    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if self._latency_ms:
            await asyncio.sleep(self._latency_ms / 1000)
        text = self._scripted_text.popleft() if self._scripted_text else self._default_text(request)
        return LLMResponse(
            text=text,
            model=request.model,
            input_tokens=len(request.system) // 4
            + sum(len(m.content) // 4 for m in request.messages),
            output_tokens=len(text) // 4,
            cached_input_tokens=len(request.system) // 4 if request.cache_system else 0,
            latency_ms=self._latency_ms,
            stop_reason="end_turn",
        )

    async def stream(self, request: LLMRequest) -> AsyncIterator[str]:
        response = await self.complete(request)
        for sentence in re.split(r"(?<=[.!?])\s+", response.text):
            if sentence:
                yield sentence + " "

    async def structured(self, request: LLMRequest, schema: type[T]) -> T:
        self.requests.append(request)
        if self._latency_ms:
            await asyncio.sleep(self._latency_ms / 1000)
        if self._scripted_structured:
            obj = self._scripted_structured.popleft()
            if isinstance(obj, schema):
                return obj
            if isinstance(obj, BaseModel):
                return schema.model_validate(obj.model_dump())
            return schema.model_validate(obj)
        return self._default_structured(request, schema)

    # ---- defaults ---------------------------------------------------------------------
    def _default_text(self, request: LLMRequest) -> str:
        purpose = request.metadata.get("purpose", "conversation")
        user = _last_user_text(request)
        if purpose == "opening":
            return (
                "Hello, and thank you for joining today. I am an AI interviewer, and this "
                "conversation is recorded so the hiring team can review it. We will talk through "
                "a few technical areas for about forty minutes. Shall we begin?"
            )
        if purpose == "closing":
            return (
                "Thank you, that brings us to the end of our conversation. The team will review "
                "it and be in touch about next steps. Do you have any questions about the process?"
            )
        if purpose == "redirect":
            return (
                "That is interesting, and I want to make sure we have time for the topic at hand, "
                "so let me bring us back to it."
            )
        if purpose == "clarify":
            return (
                "In plainer terms, I am asking about a specific situation you handled and the "
                "decisions you made in it."
            )
        if purpose == "grade_narrative":
            return "The candidate gave consistent, specific answers and reasoned about trade-offs."
        if purpose == "question":
            # Engine hot path: a neutral acknowledgement plus one question pitched at the
            # ladder level, with nothing that would trip the disclosure guard.
            topic = request.metadata.get("topic", "this area")
            sub = request.metadata.get("subtopic") or topic
            level = request.metadata.get("level", "2")
            hint = request.metadata.get("hint", "")
            if hint == "hold":
                return (
                    f"Thank you. Let me come at {sub} from a different angle: in a concrete "
                    f"{topic} scenario you have seen, what would you watch most closely, and why?"
                )
            if hint == "pivot":
                return (
                    f"Understood. Taking a simpler case of {sub}: how would you describe the "
                    "core idea to a new team member?"
                )
            by_level = {
                "1": f"Thank you. In plain terms, what does {sub} mean in the context of {topic}?",
                "2": (
                    f"Thank you, that is clear. How would you apply {sub} in a typical {topic} "
                    "situation, and why that way?"
                ),
                "3": (
                    f"Understood, thank you. Where does that approach to {sub} stop working, and "
                    "what are the trade-offs between the alternatives?"
                ),
                "4": (
                    f"Thank you. Tell me about a time {sub} went wrong in production: what "
                    "happened, and what did the post-mortem change?"
                ),
            }
            return by_level.get(level, by_level["2"])
        if purpose == "closing_answer":
            return (
                "The hiring team reviews the recorded conversation, and the recruiter who "
                "scheduled it will be in touch with next steps. Is there anything else about "
                "the process I can help with?"
            )
        # generic follow-up question
        level = request.metadata.get("level", "2")
        topic = request.metadata.get("topic", "this area")
        return (
            f"Thank you, that is clear. Staying with {topic}, at a deeper level: "
            f"what would change in your approach under production constraints? (level {level})"
            if user
            else f"Let us start with {topic}. Could you walk me through how you have used it?"
        )

    def _default_structured(self, request: LLMRequest, schema: type[T]) -> T:
        """Build a plausible instance of ``schema`` from its JSON schema and the user text."""
        user = _last_user_text(request)
        quality = _stable_unit(user, "quality")
        # Longer, more specific answers score higher so the mock exercises the ladder.
        length_bonus = min(len(user) / 600, 0.5)
        base = min(1.0, 0.3 + quality * 0.3 + length_bonus)
        name = schema.__name__
        payload: dict[str, Any]
        if name == "AnswerScore":
            payload = {
                "correctness": round(base, 2),
                "depth": round(min(1.0, base * 0.95), 2),
                "specificity": round(min(1.0, base * 0.9 + 0.05), 2),
                "hedging": "maybe" in user.lower() or "i think" in user.lower(),
                "needs_clarification": user.rstrip().endswith("?"),
                "evidence_quote": user[:160],
                "notes": "mock score",
            }
        elif name == "DriftVerdict":
            off = any(w in user.lower() for w in ("weekend", "holiday", "football", "weather"))
            payload = {
                "label": "off_topic" if off else "on_topic",
                "confidence": 0.9,
                "rationale": "mock drift verdict",
            }
        elif name == "ClarificationVerdict":
            asks = user.rstrip().endswith("?") or user.lower().startswith(
                ("what do you mean", "could you")
            )
            payload = {
                "is_clarification_request": asks,
                "kind": "restate" if asks else "none",
                "term": None,
            }
        elif name == "DisclosureVerdict":
            leaks = re.search(r"\b(rubric|score|grade|level \d|weight|other candidate)", user, re.I)
            payload = {
                "allowed": leaks is None,
                "tier": "C" if leaks else "A",
                "reason": "mock disclosure check",
                "replacement": (
                    "I am not able to share that, but I am happy to explain how the process works."
                    if leaks
                    else None
                ),
            }
        elif name == "SeedQuestionSet":
            payload = self._seed_questions(request)
        elif name == "TopicGradeOutput":
            payload = self._topic_grade(request)
        elif name == "ReportSynthesisOutput":
            fit = request.metadata.get("band_fit", "undetermined").replace("_", " ")
            payload = {
                "summary": (
                    "The candidate gave specific, structured answers on the topics covered and "
                    "reasoned about trade-offs where asked. Depth was strongest on the topics "
                    "tied to recent hands-on work and thinner where questions moved to failure "
                    "modes and evolution over time."
                ),
                "band_fit_rationale": f"The must-cover topic grades place the candidate {fit}.",
                "next_steps": (
                    "A follow-up conversation should probe the topics graded below High "
                    "Intermediate and confirm the production incident stories with references."
                ),
            }
        else:
            payload = self._from_json_schema(schema.model_json_schema(), user)
        return schema.model_validate(payload)

    def _seed_questions(self, request: LLMRequest) -> dict[str, Any]:
        """Band-appropriate seed questions for the planner, built from the request metadata."""
        topic = request.metadata.get("topic", "this area")
        subs = [s for s in request.metadata.get("subtopics", "").split(";") if s] or [topic]
        count = max(1, int(request.metadata.get("ladder_count", "1") or 1))
        senior = request.metadata.get("band", "") not in (
            "software_engineer",
            "senior_software_engineer",
        )
        ladders = []
        for i in range(count):
            sub = subs[i % len(subs)]
            if senior:
                question = (
                    f"Walk me through how you have handled {sub} on a {topic} problem in "
                    "production: what shaped the approach you took?"
                )
            else:
                question = (
                    f"Could you explain what {sub} means in the context of {topic}, and where "
                    "it matters most in day-to-day work?"
                )
            ladders.append(
                {
                    "title": f"{topic}: {sub}",
                    "seed_question": question,
                    "next_band_probe": (
                        f"If you were setting the direction on {topic} for several teams at "
                        f"once, how would your approach to {sub} change and what would you "
                        "refuse to compromise on?"
                    ),
                }
            )
        return {"ladders": ladders}

    def _topic_grade(self, request: LLMRequest) -> dict[str, Any]:
        """Deterministic post-interview topic grade driven by the transcript in the prompt."""
        ladder_count = max(1, int(request.metadata.get("ladder_count", "1") or 1))
        numbers = [
            int(n) for n in request.metadata.get("candidate_segment_numbers", "").split(",") if n
        ]
        transcript = request.system
        answers = len(numbers)
        if answers == 0:
            return {"lines": [], "strengths": [], "gaps": ["no answers recorded"], "narrative": ""}
        quality = _stable_unit(transcript, "post_quality")
        base = min(1.0, 0.3 + quality * 0.3 + min(len(transcript) / 6000, 0.4))
        level = max(1, min(4, 1 + round(base * 3)))
        lines = []
        for i in range(ladder_count):
            line_level = max(1, level - (1 if i else 0))
            scores = {
                str(lvl): round(min(1.0, base + 0.1 * (line_level - lvl)), 2)
                for lvl in range(1, line_level + 1)
            }
            if line_level < 4:
                scores[str(line_level + 1)] = round(max(0.0, base - 0.35), 2)
            lines.append(
                {
                    "ladder_number": i + 1,
                    "deepest_level": line_level,
                    "per_level_scores": scores,
                    "evidence_segment_numbers": numbers[i::ladder_count] or numbers[:1],
                    "notes": "mock post-interview grade",
                }
            )
        return {
            "lines": lines,
            "strengths": ["specific, structured answers"] if base >= 0.5 else [],
            "gaps": ["limited discussion of failure modes"] if level < 4 else [],
            "narrative": (
                "The candidate answered consistently and gave concrete detail. Depth tapered "
                "off on the hardest questions."
            ),
        }

    def _from_json_schema(self, js: dict[str, Any], seed: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        defs = js.get("$defs", {})
        for key, prop in js.get("properties", {}).items():
            out[key] = self._value_for(prop, defs, f"{seed}:{key}")
        return out

    def _value_for(self, prop: dict[str, Any], defs: dict[str, Any], seed: str) -> Any:
        if "$ref" in prop:
            ref = prop["$ref"].split("/")[-1]
            return self._from_json_schema(defs.get(ref, {}), seed)
        if "anyOf" in prop:
            for option in prop["anyOf"]:
                if option.get("type") != "null":
                    return self._value_for(option, defs, seed)
            return None
        if "enum" in prop:
            options = prop["enum"]
            return options[int(_stable_unit(seed) * len(options)) % len(options)]
        t = prop.get("type")
        if t == "string":
            return f"mock {seed.split(':')[-1]}"
        if t == "number":
            lo, hi = prop.get("minimum", 0.0), prop.get("maximum", 1.0)
            return round(lo + _stable_unit(seed) * (hi - lo), 2)
        if t == "integer":
            lo, hi = prop.get("minimum", 1), prop.get("maximum", 4)
            return int(lo + _stable_unit(seed) * (hi - lo + 1)) if hi >= lo else lo
        if t == "boolean":
            return _stable_unit(seed) > 0.5
        if t == "array":
            item = prop.get("items", {"type": "string"})
            return [self._value_for(item, defs, f"{seed}[{i}]") for i in range(2)]
        if t == "object":
            return self._from_json_schema(prop, seed)
        return None


def json_dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)
