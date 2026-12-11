"""Phrase banks per language (design doc sections 9 and 10).

Scripted lines the engine speaks without an LLM call: neutral acknowledgements, topic
transitions, redirects, clarification scaffolds, silence nudges, slow-LLM filler, ID-check
guidance, opening and closing templates. Only ``en`` exists today; adding a language means
adding a bank here and adapters elsewhere, not changing the engine.

Redirects name the topic being returned to and never comment on the digression.
Acknowledgements are neutral so the candidate cannot read grades from tone.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from string import Template

from interview_agent.prompts import AGENT_NAME, SAFE_FALLBACK

DEFAULT_LANGUAGE = "en"

PHRASES: dict[str, dict[str, Sequence[str]]] = {
    "en": {
        "acknowledgement": (
            "Thank you, that is clear.",
            "Understood, thank you.",
            "Thank you.",
            "Noted, thank you.",
            "Thank you for walking me through that.",
        ),
        "transition": (
            "Let us move on to $topic.",
            "I would like to turn to $topic next.",
            "Thank you; let us spend some time on $topic now.",
            "Moving on, I want to ask you about $topic.",
        ),
        "transition_resume": (
            "You mention $claim in your background, so let us turn to $topic.",
            "Your resume touches on $claim; I would like to ask about $topic.",
        ),
        "next_line": (
            "Staying with $topic, let us take a different angle.",
            "Still on $topic, I have one more line of questions.",
        ),
        "redirect": (
            "That is interesting, and I want to make sure we have time for $topic, "
            "so let me bring us back to that.",
            "I would like to come back to $topic so we cover it properly.",
            "Let me return us to $topic for a moment.",
        ),
        "redirect_adjacent": (
            "Thank you; let me bring us back to $topic specifically.",
            "I want to stay close to $topic, so let me narrow us back to that.",
        ),
        "clarify_restate": (
            "Of course. Let me put the question another way.",
            "Certainly, I will rephrase it.",
        ),
        "clarify_define_term": (
            "Happy to define that first.",
            "Let me clarify the term before you answer.",
        ),
        "clarify_scope": (
            "Let me narrow the scope so it is easier to answer.",
            "Good question; let me bound it a little.",
        ),
        "clarify_example": (
            "Let me make it concrete with a short scenario.",
            "Here is a bounded example to reason about.",
        ),
        "clarify_confirm": (
            "Let me confirm what I am asking.",
            "To make sure we are talking about the same thing:",
        ),
        "clarify_moving_on": (
            "That is fine; let us leave that question there and move on.",
            "No problem at all; let us set that one aside and continue.",
        ),
        "silence_nudge": (
            "Take your time; would it help if I rephrased the question?",
            "No rush at all. Would you like me to repeat the question?",
        ),
        "filler": (
            "Let me think about that for a moment.",
            "One moment while I consider that.",
        ),
        "tier_b_time_left": (
            "We have roughly $minutes minutes left in the questioning part of the interview.",
        ),
        "tier_b_skip": (
            "Of course, we can skip that one. Let us move on.",
            "That is fine, we can set that question aside.",
        ),
        "tier_b_repeat": (
            "Certainly, here is the question again.",
            "Of course. Once more:",
        ),
        "id_check": (
            "Before we begin, please hold your photo ID up to the camera so the writing "
            "is readable, and keep it still for a moment.",
            "Thank you. Now please look straight at the camera so I can capture a clear "
            "picture of you.",
            "That did not come through clearly; let us try once more with the ID a little "
            "closer to the camera.",
            "Thank you, that is done. Let us carry on with the interview.",
        ),
        "opening": (
            "Hello $first_name, I am $agent_name, an AI interviewer, and I will be talking "
            "with you today. This conversation is recorded so the hiring team can review "
            "it, and we will spend about $minutes minutes on a few technical areas. Are "
            "you ready to begin?",
        ),
        "resume_after_pause": (
            "Apologies for the pause, $first_name; we are back and I will pick up where "
            "we left off. $question",
        ),
        "closing": (
            "Thank you for your time today, $first_name; that brings us to the end of the "
            "questions. $closing_script Do you have any questions about the process "
            "before we finish?",
        ),
        "closing_thanked": (
            "That brings us to the end of the questions, $first_name. $closing_script "
            "Do you have any questions about the process before we finish?",
        ),
        "goodbye": (
            "Thank you again, $first_name, and goodbye for now.",
            "That is everything from me; thank you, $first_name, and goodbye.",
        ),
        "stop_requested": (
            "Of course, we can stop here. Thank you for your time, $first_name; the "
            "recruiter who scheduled this conversation will be in touch about next steps.",
        ),
        "safe_fallback": (SAFE_FALLBACK,),
        "process_only": ("I can only answer questions about the process itself.",),
    }
}

SENTENCE_RE = r"(?<=[.!?])\s+"


class PhraseBank:
    """Seedable access to one language's phrases."""

    def __init__(self, language: str = DEFAULT_LANGUAGE, rng: random.Random | None = None) -> None:
        if language not in PHRASES:
            language = DEFAULT_LANGUAGE
        self.language = language
        self._bank = PHRASES[language]
        self._rng = rng or random.Random(0)

    def pick(self, key: str, **variables: object) -> str:
        options = self._bank[key]
        template = options[0] if len(options) == 1 else self._rng.choice(list(options))
        values = {"agent_name": AGENT_NAME, **{k: str(v) for k, v in variables.items()}}
        return Template(template).safe_substitute(values)

    # Convenience wrappers ---------------------------------------------------------------
    def acknowledgement(self) -> str:
        return self.pick("acknowledgement")

    def transition(self, topic: str, *, claim: str | None = None) -> str:
        if claim:
            return self.pick("transition_resume", topic=topic, claim=claim)
        return self.pick("transition", topic=topic)

    def next_line(self, topic: str) -> str:
        return self.pick("next_line", topic=topic)

    def redirect(self, topic: str, *, adjacent: bool = False) -> str:
        return self.pick("redirect_adjacent" if adjacent else "redirect", topic=topic)

    def clarification(self, kind: str) -> str:
        key = f"clarify_{kind}" if f"clarify_{kind}" in self._bank else "clarify_restate"
        return self.pick(key)

    def clarification_cap(self) -> str:
        return self.pick("clarify_moving_on")

    def silence_nudge(self) -> str:
        return self.pick("silence_nudge")

    def filler(self) -> str:
        return self.pick("filler")

    def id_check(self, step: int) -> str:
        lines = self._bank["id_check"]
        return lines[max(0, min(step, len(lines) - 1))]

    def opening(self, first_name: str, minutes: int) -> str:
        return self.pick("opening", first_name=first_name, minutes=minutes)

    def resume_after_pause(self, first_name: str, question: str) -> str:
        return self.pick("resume_after_pause", first_name=first_name, question=question)

    def closing(self, first_name: str, closing_script: str) -> str:
        script = closing_script.strip()
        if script and script[-1] not in ".!?":
            script += "."
        key = "closing_thanked" if script.lower().startswith("thank") else "closing"
        return self.pick(key, first_name=first_name, closing_script=script)

    def goodbye(self, first_name: str) -> str:
        return self.pick("goodbye", first_name=first_name)

    def stop_requested(self, first_name: str) -> str:
        return self.pick("stop_requested", first_name=first_name)

    def time_left(self, minutes: int) -> str:
        return self.pick("tier_b_time_left", minutes=minutes)

    def repeat(self) -> str:
        return self.pick("tier_b_repeat")

    def skip(self) -> str:
        return self.pick("tier_b_skip")

    def safe_fallback(self) -> str:
        return self.pick("safe_fallback")


def available_languages() -> list[str]:
    return sorted(PHRASES)
