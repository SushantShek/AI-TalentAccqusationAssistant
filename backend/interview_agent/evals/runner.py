"""Golden-set evaluation of the post-interview topic grader.

Each golden case is a transcript for one topic plus the grade a human reviewer assigned.
The runner pushes every case through :class:`PostInterviewGrader` (the same code path as
production, including parsing, evidence mapping and roll-up) and compares the result to
the human grade.

Two modes:

* ``replay`` (default, offline, deterministic): the model's structured output is taken from
  the case's ``reference_model_output`` and served by the mock LLM. This regression-tests
  everything *around* the model -- schema handling, level clamping, roll-up, grade mapping.
  It says nothing about model quality.
* ``live``: the configured LLM (``LLM_PROVIDER=anthropic``) grades each case. This is the
  run that must gate prompt and model changes. ``--record`` writes the raw model outputs
  back into the case files so later replay runs track real behaviour.

Usage::

    python -m interview_agent.evals.runner                       # replay, gated
    python -m interview_agent.evals.runner --mode live --record  # needs ANTHROPIC_API_KEY
    python -m interview_agent.evals.runner --mode live --repeats 5   # stability
    python -m interview_agent.evals.runner --mode live --repeats 5   # grade stability
    python -m interview_agent.evals.runner --json out.json --baseline prev.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, Field

from interview_agent.config import get_settings
from interview_agent.core.grading import PostInterviewGrader, TopicGradeOutput
from interview_agent.core.levels import ExperienceBand, Grade
from interview_agent.core.models import Speaker, TranscriptSegment
from interview_agent.evals.metrics import (
    CaseResult,
    Summary,
    check_thresholds,
    summarise,
    summarise_by,
)
from interview_agent.prompts import PROMPT_VERSION
from interview_agent.providers.base import LLMProvider
from interview_agent.providers.llm.mock import MockLLM

PACKAGE_DIR = Path(__file__).resolve().parent
DEFAULT_CASES_DIR = PACKAGE_DIR / "golden"
DEFAULT_THRESHOLDS = PACKAGE_DIR / "thresholds.json"


class GoldenSegment(BaseModel):
    speaker: Speaker
    text: str


class GoldenLadder(BaseModel):
    title: str
    seed_question: str = ""


class GoldenCase(BaseModel):
    id: str
    band: ExperienceBand
    topic: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    ladders: list[GoldenLadder]
    segments: list[GoldenSegment]
    #: Grade assigned by a human reviewer -- the label under test.
    human_grade: Grade
    #: Structured grader output used by replay mode. Hand-authored until ``--record``
    #: overwrites it with a real model response.
    reference_model_output: TopicGradeOutput | None = None
    reference_source: Literal["hand_authored", "recorded"] = "hand_authored"
    #: Documented grader behaviour the human label disagrees with. Reported, but excluded
    #: from the gate; the run says when it starts passing so the marker can be removed.
    known_issue: str | None = None


def load_cases(
    directory: Path = DEFAULT_CASES_DIR, *, tags: set[str] | None = None
) -> list[GoldenCase]:
    cases: list[GoldenCase] = []
    for path in sorted(directory.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        for item in raw if isinstance(raw, list) else [raw]:
            case = GoldenCase.model_validate(item)
            if tags and not tags.intersection(case.tags):
                continue
            cases.append(case)
    ids = [c.id for c in cases]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate golden case ids: {sorted(dupes)}")
    return cases


def load_thresholds(path: Path = DEFAULT_THRESHOLDS) -> dict[str, float]:
    return {k: float(v) for k, v in json.loads(path.read_text(encoding="utf-8")).items()}


def _segments(case: GoldenCase, interview_id: UUID) -> list[TranscriptSegment]:
    out: list[TranscriptSegment] = []
    t = 0
    for i, seg in enumerate(case.segments):
        dur = 1500 + 60 * len(seg.text)
        out.append(
            TranscriptSegment(
                id=uuid5(NAMESPACE_URL, f"{case.id}/seg/{i}"),
                interview_id=interview_id,
                speaker=seg.speaker,
                text=seg.text,
                start_ms=t,
                end_ms=t + dur,
            )
        )
        t += dur + 400
    return out


async def grade_case(
    case: GoldenCase, llm: LLMProvider
) -> tuple[CaseResult, dict[str, Any] | None]:
    interview_id = uuid5(NAMESPACE_URL, f"{case.id}/interview")
    topic_id = uuid5(NAMESPACE_URL, f"{case.id}/topic")
    ladders = [
        {
            "id": str(uuid5(NAMESPACE_URL, f"{case.id}/ladder/{i}")),
            "title": lad.title,
            "seed_question": lad.seed_question,
        }
        for i, lad in enumerate(case.ladders)
    ]
    grader = PostInterviewGrader()
    result = CaseResult(
        case_id=case.id,
        band=case.band.value,
        tags=list(case.tags),
        expected=case.human_grade,
        predicted=None,
        known_issue=case.known_issue,
    )
    try:
        line_grades, topic_grade = await grader.grade_topic(
            interview_id=interview_id,
            topic_id=topic_id,
            topic_name=case.topic,
            band=case.band,
            ladders=ladders,
            segments=_segments(case, interview_id),
            llm=llm,
        )
    except Exception as exc:
        result.error = f"{type(exc).__name__}: {exc}"
        return result, None
    result.predicted = topic_grade.grade
    result.notes = (
        f"level={topic_grade.level} lines={[lg.deepest_level for lg in line_grades]} "
        f"confidence={topic_grade.confidence.value}"
    )
    return result, grader.raw_topic_outputs.get(str(topic_id))


async def run_eval(
    cases: list[GoldenCase],
    *,
    mode: Literal["replay", "live"],
    llm: LLMProvider | None = None,
    concurrency: int = 4,
    repeats: int = 1,
) -> tuple[list[CaseResult], dict[str, dict[str, Any] | None]]:
    sem = asyncio.Semaphore(concurrency)
    raw: dict[str, dict[str, Any] | None] = {}

    async def once(case: GoldenCase) -> tuple[CaseResult, dict[str, Any] | None]:
        async with sem:
            if mode == "replay":
                if case.reference_model_output is None:
                    return (
                        CaseResult(
                            case_id=case.id,
                            band=case.band.value,
                            tags=list(case.tags),
                            expected=case.human_grade,
                            predicted=None,
                            known_issue=case.known_issue,
                            error="no reference_model_output for replay mode",
                        ),
                        None,
                    )
                provider: LLMProvider = MockLLM()
                provider.script_structured(case.reference_model_output)  # type: ignore[attr-defined]
            else:
                if llm is None:
                    raise ValueError("live mode needs an LLM provider")
                provider = llm
            return await grade_case(case, provider)

    async def one(case: GoldenCase) -> CaseResult:
        runs = await asyncio.gather(*(once(case) for _ in range(max(1, repeats))))
        first, first_raw = runs[0]
        raw[case.id] = first_raw
        if len(runs) == 1:
            return first
        samples = [r.predicted for r, _ in runs]
        # Most common grade wins; ties keep the earliest. Errors (None) never win a tie
        # against a real grade.
        graded = [g for g in samples if g is not None]
        mode_grade = Counter(graded).most_common(1)[0][0] if graded else None
        first.predicted = mode_grade
        first.samples = samples
        first.error = next((r.error for r, _ in runs if r.error and mode_grade is None), None)
        return first

    results = await asyncio.gather(*(one(c) for c in cases))
    return list(results), raw


# --------------------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------------------


def build_report(
    results: list[CaseResult], *, mode: str, thresholds: dict[str, float]
) -> dict[str, Any]:
    settings = get_settings()
    gated = [r for r in results if not r.known_issue]
    overall = summarise(gated)
    return {
        "mode": mode,
        "prompt_version": PROMPT_VERSION,
        "grading_model": settings.llm_grading_model if mode == "live" else "replay",
        "overall": overall.to_dict(),
        "by_band": {k: v.to_dict() for k, v in summarise_by(gated, "band").items()},
        "by_tag": {k: v.to_dict() for k, v in summarise_by(gated, "tag").items()},
        "failures": check_thresholds(overall, thresholds),
        "cases": [
            {
                "id": r.case_id,
                "band": r.band,
                "expected": r.expected.value,
                "predicted": r.predicted.value if r.predicted else None,
                "distance": r.distance,
                "error": r.error,
                "notes": r.notes,
                "known_issue": r.known_issue,
                "samples": [g.value if g else None for g in r.samples],
                "stability": r.stability,
            }
            for r in results
        ],
    }


def _fmt(s: Summary) -> str:
    mae = f"{s.mean_abs_error:.2f}" if s.mean_abs_error is not None else "-"
    bias = f"{s.bias:+.2f}" if s.bias is not None else "-"
    stab = f"  stability={s.stability:.0%}" if s.stability is not None else ""
    return (
        f"n={s.n:<3} exact={s.exact:.0%}  within-1={s.within_one:.0%}  MAE={mae}  "
        f"bias={bias}  off>=2={s.off_by_two_or_more}  errors={s.errors}{stab}"
    )


def render_text(
    report: dict[str, Any], results: list[CaseResult], baseline: dict[str, Any] | None
) -> str:
    lines = [
        f"Golden-set eval  mode={report['mode']}  prompt={report['prompt_version']}  "
        f"model={report['grading_model']}",
        "",
        "overall      " + _fmt(Summary(**report["overall"])),
    ]
    for key, label in (("by_band", "band"), ("by_tag", "tag")):
        for name, s in report[key].items():
            lines.append(f"{label}:{name:<28} " + _fmt(Summary(**s)))
    unstable = [r for r in results if r.stability < 1.0]
    if unstable:
        lines += ["", "unstable across repeated runs:"]
        for r in unstable:
            tally = ", ".join(
                f"{g.value if g else 'ERROR'} x{n}" for g, n in Counter(r.samples).most_common()
            )
            lines.append(f"  {r.case_id}: human={r.expected.value}  {tally}")
    known = [r for r in results if r.known_issue]
    misses = [r for r in results if not r.exact and not r.known_issue]
    if misses:
        lines += ["", "mismatches:"]
        for r in misses:
            got = r.predicted.value if r.predicted else f"ERROR ({r.error})"
            lines.append(f"  {r.case_id}: human={r.expected.value} model={got}  {r.notes}")
    if known:
        lines += ["", "known issues (excluded from the gate):"]
        for r in known:
            got = r.predicted.value if r.predicted else f"ERROR ({r.error})"
            state = "now passes -- remove known_issue" if r.exact else "still failing"
            lines.append(
                f"  {r.case_id}: human={r.expected.value} model={got}  [{state}] {r.known_issue}"
            )
    if baseline:
        prev = {c["id"]: c["predicted"] for c in baseline.get("cases", [])}
        changed = [
            r
            for r in results
            if r.case_id in prev and prev[r.case_id] != (r.predicted.value if r.predicted else None)
        ]
        lines += ["", f"changed vs baseline ({baseline.get('prompt_version')}): {len(changed)}"]
        for r in changed:
            now = r.predicted.value if r.predicted else None
            lines.append(f"  {r.case_id}: {prev[r.case_id]} -> {now}  (human={r.expected.value})")
    lines.append("")
    if report["failures"]:
        lines.append("GATE FAILED:")
        lines += [f"  - {f}" for f in report["failures"]]
    else:
        lines.append("gate passed")
    return "\n".join(lines)


def _record(cases: list[GoldenCase], raw: dict[str, dict[str, Any] | None], directory: Path) -> int:
    """Write recorded model outputs back into the case files that own each case."""
    updated = 0
    for path in sorted(directory.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data if isinstance(data, list) else [data]
        touched = False
        for item in items:
            out = raw.get(item.get("id", ""))
            if out is not None:
                item["reference_model_output"] = out
                item["reference_source"] = "recorded"
                touched = True
                updated += 1
        if touched:
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return updated


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--mode", choices=["replay", "live"], default="replay")
    p.add_argument("--cases", type=Path, default=DEFAULT_CASES_DIR)
    p.add_argument("--thresholds", type=Path, default=DEFAULT_THRESHOLDS)
    p.add_argument(
        "--tag", action="append", default=[], help="only cases with this tag (repeatable)"
    )
    p.add_argument("--json", type=Path, help="write the full report here")
    p.add_argument("--baseline", type=Path, help="previous --json report to diff against")
    p.add_argument(
        "--record", action="store_true", help="live mode: store model outputs in the case files"
    )
    p.add_argument(
        "--repeats", type=int, default=1, help="run each case N times (live: measures stability)"
    )
    p.add_argument("--no-gate", action="store_true", help="always exit 0")
    args = p.parse_args(argv)

    cases = load_cases(args.cases, tags=set(args.tag) or None)
    if not cases:
        print("no golden cases found", file=sys.stderr)
        return 2
    llm: LLMProvider | None = None
    if args.mode == "live":
        from interview_agent.providers.registry import build_llm

        llm = build_llm()
        if llm.name == "mock":
            print("live mode needs LLM_PROVIDER=anthropic (got mock)", file=sys.stderr)
            return 2
    elif args.record:
        print("--record only makes sense with --mode live", file=sys.stderr)
        return 2

    results, raw = asyncio.run(run_eval(cases, mode=args.mode, llm=llm, repeats=args.repeats))
    thresholds = load_thresholds(args.thresholds)
    report = build_report(results, mode=args.mode, thresholds=thresholds)
    baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else None
    print(render_text(report, results, baseline))
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.record:
        print(f"recorded {_record(cases, raw, args.cases)} case(s)")
    return 0 if (args.no_gate or not report["failures"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
