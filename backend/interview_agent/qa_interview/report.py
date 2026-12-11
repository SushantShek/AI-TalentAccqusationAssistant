"""Plain-text interview report: ``reports/<Candidate>_<YYYY-MM-DD>_<HH-MM-SS>.txt``."""

from __future__ import annotations

import os
import re
import textwrap
from pathlib import Path

from interview_agent.qa_interview.session import InterviewResult, QuestionResult

# backend/interview_agent/qa_interview/report.py -> repository root
DEFAULT_REPORTS_DIR = Path(
    os.environ.get("REPORTS_DIR") or Path(__file__).resolve().parents[3] / "reports"
)
WIDTH = 92

_STATUS = {
    "answered": "answered",
    "declined": "candidate did not know / declined",
    "timed_out": "time limit reached while answering",
    "not_reached": "not asked (interview ended first)",
}


def safe_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", name.strip()).strip("_")
    return cleaned or "candidate"


def report_filename(result: InterviewResult) -> str:
    return f"{safe_name(result.candidate)}_{result.started_at:%Y-%m-%d_%H-%M-%S}.txt"


def _wrap(text: str, indent: str = "    ") -> str:
    return textwrap.fill(text or "-", width=WIDTH, initial_indent=indent, subsequent_indent=indent)


def _mmss(seconds: float) -> str:
    s = round(seconds)
    return f"{s // 60:02d}:{s % 60:02d}"


def _question_block(i: int, r: QuestionResult) -> str:
    q = r.question
    if q.kind == "screening":
        parts = (
            f"good-answer match {r.definition_score:g} / 1, scaled to 2"
            if not q.red_flags
            else f"good-answer match {r.definition_score:g} / 1, "
            f"red-flag check {r.why_score:g} / 1 (1 = none found)"
        )
        tag = "SCREENING  "
    else:
        parts = f"definition {r.definition_score:g} / 1, why {r.why_score:g} / 1"
        tag = ""
    lines = [
        textwrap.fill(f"Q{i}. {tag}{q.question}", width=WIDTH, subsequent_indent="    "),
        f"    Score: {r.score:g} / 2   ({parts})   [{_STATUS[r.status]}]",
    ]
    if r.red_flag:
        lines.append("    ** RED FLAG for reviewer: see 'Red flag' below. **")
    lines += ["    Candidate answer:", _wrap(r.answer, "      ")]
    if r.asked_why:
        lines += ["    Candidate answer to the 'why' follow-up:", _wrap(r.why_answer, "      ")]
    if q.kind == "screening":
        lines += ["    Reference - what a good answer sounds like:", _wrap(q.good_answer, "      ")]
        if q.red_flags:
            lines += ["    Reference - red flag / do not schedule:", _wrap(q.red_flags, "      ")]
    else:
        lines += [
            "    Reference - definition:",
            _wrap(q.definition, "      "),
            "    Reference - why it matters:",
            _wrap(q.why, "      "),
        ]
    if r.notes:
        lines += ["    Reviewer note:", _wrap(r.notes, "      ")]
    return "\n".join(lines)


def _flag_lines(result: InterviewResult) -> list[str]:
    flagged = [f"Q{i}" for i, r in enumerate(result.results, 1) if r.red_flag]
    if not flagged:
        return []
    return [
        f"SCREENING RED FLAGS : {', '.join(flagged)} -- the screening guide says do not schedule",
        "when these apply. A reviewer must confirm against the answers below.",
        "",
    ]


def render_report(result: InterviewResult) -> str:
    rule = "=" * WIDTH
    asked = sum(1 for r in result.results if r.status != "not_reached")
    head = [
        rule,
        "INTERVIEW REPORT",
        rule,
        f"Candidate        : {result.candidate}",
        f"Date / time      : {result.started_at:%Y-%m-%d %H:%M:%S}",
        f"Duration         : {_mmss(result.duration_s)} of {_mmss(result.time_limit_s)} allowed"
        + ("  (ended at the time limit)" if result.ended_by_time_limit else "")
        + ("  (candidate left early)" if result.candidate_left else ""),
        f"Questions asked  : {asked} of {len(result.results)}",
        "",
        f"OVERALL SCORE    : {result.score_out_of_10:g} / 10",
        "",
        *_flag_lines(result),
        "Scoring: each question is worth 2 points. Concept questions: 1 for the definition and",
        "1 for the 'why'. Screening questions: 1 for matching a good answer and 1 for having no",
        "red flag (a question with no listed red flags scores its good-answer match x 2). Each",
        "part is marked 0, 0.5 or 1 against the reference. The total is scaled to 10.",
        "Questions not reached before the interview ended score 0. This is a draft for a human",
        "reviewer; it is not a hiring decision.",
        "",
        rule,
        *(
            ["CANDIDATE INTRODUCTION (not scored)", rule, _wrap(result.intro), "", rule]
            if result.intro
            else []
        ),
        "QUESTIONS",
        rule,
    ]
    body = [_question_block(i, r) + "\n" for i, r in enumerate(result.results, 1)]
    transcript = [rule, "FULL TRANSCRIPT", rule]
    for t, who, text in result.transcript:
        transcript.append(f"[{_mmss(t)}] {who.capitalize()}:")
        transcript.append(_wrap(text))
    return "\n".join([*head, *body, *transcript, ""])


def write_report(result: InterviewResult, directory: Path | None = None) -> Path:
    directory = directory or DEFAULT_REPORTS_DIR
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / report_filename(result)
    path.write_text(render_report(result), encoding="utf-8")
    return path
