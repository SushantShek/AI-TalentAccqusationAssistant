"""Interview modes: which interviewer runs a room.

Two flows exist side by side and must stay independent:

* ``question_bank``: the fixed five-question interview (``interview_agent.qa_interview``,
  ``agent.qa_live`` / ``agent.qa_engine``): 2 screening + 3 concept questions drawn from the
  bank, no ID-check step, 20-minute limit, text report plus ``qa_interviews`` rows.
* ``plan``: the adaptive topic-sheet interviewer (``core.engine``): plan generated from the
  sheet and the resume, depth ladders, sidecars, ID check, per-topic grading and report.
* ``copilot``: a human interviewer asks the questions (for example on a Teams call) and the
  console's interviewer tab supplies them: a curated list built from the resume claims, one
  question at a time with "follow up" or "new topic", answers captured by typing or by
  speech-to-text, scored live and graded by the same post-interview pipeline
  (``core.copilot``).

The mode is chosen **per interview** when it is scheduled (``InterviewCreate.interview_mode``)
and stored on the row, so a scheduled interview keeps its format whatever the deployment's
default is later changed to. ``Settings.interview_mode`` (``INTERVIEW_MODE``) is only the
default for interviews that did not pick one, including rows created before the column
existed. The agent asks the API which mode applies (``GET /agent/v1/interviews/{id}/mode``)
before it decides which flow to run, so nothing has to be restarted to switch.
"""

from __future__ import annotations

from typing import Literal, get_args

InterviewMode = Literal["question_bank", "plan", "copilot"]
AgentFlow = Literal["question_bank_text", "question_bank_voice", "plan", "copilot"]

INTERVIEW_MODES: tuple[str, ...] = get_args(InterviewMode)
DEFAULT_INTERVIEW_MODE: InterviewMode = "question_bank"


def effective_interview_mode(stored: str | None, default: str | None) -> InterviewMode:
    """The mode a room runs in: the interview's own choice, else the deployment default."""
    for candidate in (stored, default):
        if candidate in INTERVIEW_MODES:
            return candidate  # type: ignore[return-value]
    return DEFAULT_INTERVIEW_MODE


def agent_flow(mode: str, *, text_mode: bool) -> AgentFlow:
    """Which code path the LiveKit worker takes for a room.

    * question bank over text (mock STT/TTS): the lightweight ``qa_live`` loop;
    * question bank over voice: ``QABankEngine`` behind the voice pipeline and session;
    * plan: the adaptive engine behind the same pipeline and session, with the ID check.
    """
    if mode == "plan":
        return "plan"
    if mode == "copilot":
        # No room: a human interviewer runs the conversation (Teams or otherwise) and the
        # console copilot records it. A worker dispatched to such a room has nothing to do.
        return "copilot"
    return "question_bank_text" if text_mode else "question_bank_voice"
