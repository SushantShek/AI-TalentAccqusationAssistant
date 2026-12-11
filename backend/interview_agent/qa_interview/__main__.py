"""Console runner.

    python -m interview_agent.qa_interview --name "Asha Rao" --resume resume.pdf

Writes ``reports/<Name>_<date>_<time>.txt`` at the repository root when the interview ends
(completed, time limit reached, or candidate left). With ``LLM_PROVIDER=anthropic`` answers
are graded by the grading model; otherwise a keyword fallback is used.
"""

from __future__ import annotations

import argparse
import asyncio
import random
import sys
import threading
from pathlib import Path

from interview_agent.core.parsers.resume import ResumeParseError, extract_resume_text
from interview_agent.qa_interview.bank import DEFAULT_BANK, load_bank, select_questions
from interview_agent.qa_interview.grader import AnswerGrader, KeywordGrader, LLMAnswerGrader
from interview_agent.qa_interview.report import DEFAULT_REPORTS_DIR, write_report
from interview_agent.qa_interview.session import CandidateLeft, QAInterview


class ConsoleChannel:
    """stdin/stdout channel. A daemon thread reads lines so a time-out never blocks exit."""

    def __init__(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._queue: asyncio.Queue[str | None] = asyncio.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in sys.stdin:
            # Piped input on Windows can start with a byte-order mark; drop it.
            self._loop.call_soon_threadsafe(self._queue.put_nowait, line.rstrip("\r\n").lstrip("﻿"))
        self._loop.call_soon_threadsafe(self._queue.put_nowait, None)

    async def say(self, text: str) -> None:
        print(f"\nInterviewer: {text}\n> ", end="", flush=True)

    async def hear(self, timeout_s: float) -> str | None:
        try:
            line = await asyncio.wait_for(self._queue.get(), timeout_s)
        except TimeoutError:
            return None
        if line is None:
            raise CandidateLeft
        return line


def _grader(kind: str) -> AnswerGrader:
    if kind == "keyword":
        return KeywordGrader()
    from interview_agent.providers.registry import build_llm

    llm = build_llm()
    if llm.name == "mock" and kind == "auto":
        print("[grader] LLM_PROVIDER is mock: using the keyword fallback grader.", file=sys.stderr)
        return KeywordGrader()
    print(f"[grader] using {llm.name} grading model.", file=sys.stderr)
    return LLMAnswerGrader(llm)


async def _amain(args: argparse.Namespace) -> int:
    name = args.name or input("Candidate name: ").strip()
    if not name:
        print("A candidate name is required.", file=sys.stderr)
        return 2
    resume_text = ""
    if args.resume:
        path = Path(args.resume)
        try:
            resume_text = extract_resume_text(path.read_bytes(), path.name)
        except (OSError, ResumeParseError) as exc:
            print(
                f"[resume] could not read {path}: {exc}; picking questions without it.",
                file=sys.stderr,
            )
    bank = load_bank(Path(args.bank))
    questions = select_questions(
        bank,
        resume_text,
        count=args.questions,
        screening=args.screening,
        rng=random.Random(args.seed),
    )
    interview = QAInterview(
        candidate=name,
        questions=questions,
        channel=ConsoleChannel(),
        grader=_grader(args.grader),
        time_limit_s=args.minutes * 60,
    )
    result = await interview.run()
    path = write_report(result, Path(args.reports_dir))
    print(f"\n\nReport written to {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--name", help="candidate name (prompted if omitted)")
    p.add_argument(
        "--resume", help="resume file (.pdf, .docx or .txt) used to pick relevant questions"
    )
    p.add_argument("--questions", type=int, default=5, help="total questions to ask")
    p.add_argument(
        "--screening", type=int, default=2, help="how many of them are screening questions"
    )
    p.add_argument("--minutes", type=float, default=20)
    p.add_argument("--bank", default=str(DEFAULT_BANK))
    p.add_argument("--reports-dir", default=str(DEFAULT_REPORTS_DIR))
    p.add_argument("--grader", choices=["auto", "llm", "keyword"], default="auto")
    p.add_argument("--seed", type=int, help="fix the random draw (testing)")
    return asyncio.run(_amain(p.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
