"""Golden-set eval harness: replay gate plus tests of the harness itself."""

from __future__ import annotations

from interview_agent.core.grading import LineGradeOutput, TopicGradeOutput
from interview_agent.core.levels import Grade
from interview_agent.evals.metrics import CaseResult, check_thresholds, summarise
from interview_agent.evals.runner import (
    GoldenCase,
    build_report,
    load_cases,
    load_thresholds,
    run_eval,
)


def _result(expected: Grade, predicted: Grade | None, cid: str = "c") -> CaseResult:
    return CaseResult(
        case_id=cid, band="software_engineer", tags=[], expected=expected, predicted=predicted
    )


async def test_replay_golden_set_passes_gate() -> None:
    cases = load_cases()
    assert len(cases) >= 10
    results, _ = await run_eval(cases, mode="replay")
    report = build_report(results, mode="replay", thresholds=load_thresholds())
    assert report["failures"] == []


async def test_known_issue_cases_are_tracked_and_excluded_from_gate() -> None:
    base = next(c for c in load_cases() if c.human_grade is Grade.ADVANCED)
    # A case whose human label disagrees with the grader, marked as a documented issue.
    case = base.model_copy(update={"human_grade": Grade.BEGINNER, "known_issue": "documented"})
    results, _ = await run_eval([case], mode="replay")
    report = build_report(results, mode="replay", thresholds=load_thresholds())
    assert report["overall"]["n"] == 0  # nothing gated
    assert not results[0].exact
    assert report["cases"][0]["known_issue"] == "documented"


async def test_gate_fails_when_grades_degrade() -> None:
    """Corrupt every reference output to claim level 1: the gate must go red."""
    cases = [c for c in load_cases() if not c.known_issue and c.human_grade is Grade.ADVANCED]
    assert cases
    degraded: list[GoldenCase] = []
    for c in cases:
        assert c.reference_model_output is not None
        out = c.reference_model_output.model_copy(
            update={
                "lines": [
                    LineGradeOutput(
                        ladder_number=1, deepest_level=1, per_level_scores={"1": 0.7, "2": 0.1}
                    )
                ]
            }
        )
        degraded.append(c.model_copy(update={"reference_model_output": out}))
    results, _ = await run_eval(degraded, mode="replay")
    report = build_report(results, mode="replay", thresholds=load_thresholds())
    assert report["failures"]
    assert report["overall"]["off_by_two_or_more"] == len(degraded)


async def test_replay_without_reference_output_is_an_error_not_a_crash() -> None:
    case = load_cases()[0].model_copy(update={"reference_model_output": None})
    results, _ = await run_eval([case], mode="replay")
    assert results[0].predicted is None and results[0].error


def test_case_ids_unique_and_labelled() -> None:
    cases = load_cases()
    assert len({c.id for c in cases}) == len(cases)
    assert {c.band for c in cases} >= {
        "software_engineer",
        "senior_software_engineer",
        "architect",
    }
    assert {c.human_grade for c in cases} == set(Grade)


def test_metrics_exact_within_one_and_bias() -> None:
    rs = [
        _result(Grade.BEGINNER, Grade.BEGINNER),
        _result(Grade.INTERMEDIATE, Grade.HIGH_INTERMEDIATE),  # +1 lenient
        _result(Grade.BEGINNER, Grade.ADVANCED),  # +3 lenient
        _result(Grade.ADVANCED, Grade.HIGH_INTERMEDIATE),  # -1 strict
    ]
    s = summarise(rs)
    assert s.exact == 0.25
    assert s.within_one == 0.75
    assert s.off_by_two_or_more == 1
    assert s.mean_abs_error == 1.25
    assert s.bias == 0.75
    assert s.confusion["beginner"]["advanced"] == 1


def test_metrics_not_enough_evidence_and_errors() -> None:
    rs = [
        _result(Grade.NOT_ENOUGH_EVIDENCE, Grade.NOT_ENOUGH_EVIDENCE),
        _result(Grade.NOT_ENOUGH_EVIDENCE, Grade.BEGINNER),
        _result(Grade.INTERMEDIATE, None),
    ]
    s = summarise(rs)
    assert s.nee_agreement == 0.5
    assert s.errors == 1
    # NEE vs a ranked grade has no ordinal distance, so it can never count as within-one.
    assert not rs[1].within_one
    failures = check_thresholds(s, {"min_nee_agreement": 1.0, "max_errors": 0})
    assert len(failures) == 2


def test_threshold_bias_direction_reported() -> None:
    s = summarise([_result(Grade.BEGINNER, Grade.INTERMEDIATE)] * 3)
    (msg,) = check_thresholds(s, {"max_abs_bias": 0.35})
    assert "lenient" in msg


class _FlakyLLM:
    """Structured-output fake that alternates between two grader answers."""

    name = "flaky"

    def __init__(self, outputs: list[TopicGradeOutput]) -> None:
        self._outputs = outputs
        self._i = 0

    async def structured(self, request: object, schema: type) -> TopicGradeOutput:
        out = self._outputs[self._i % len(self._outputs)]
        self._i += 1
        return out


def _single_line(level: int) -> TopicGradeOutput:
    return TopicGradeOutput(
        lines=[
            LineGradeOutput(
                ladder_number=1,
                deepest_level=level,
                per_level_scores={str(n): 0.8 for n in range(1, level + 1)},
                evidence_segment_numbers=[2],
            )
        ]
    )


async def test_repeats_report_mode_and_stability() -> None:
    case = next(c for c in load_cases() if c.id == "swe-idem-high")
    # 3 x level 3 (High Intermediate), 1 x level 4 (Advanced), in a fixed order.
    llm = _FlakyLLM([_single_line(3), _single_line(3), _single_line(4), _single_line(3)])
    results, _ = await run_eval([case], mode="live", llm=llm, repeats=4, concurrency=1)  # type: ignore[arg-type]
    (r,) = results
    assert r.predicted is Grade.HIGH_INTERMEDIATE  # the mode, not the last sample
    assert sorted(g.value for g in r.samples if g) == [
        "advanced",
        "high_intermediate",
        "high_intermediate",
        "high_intermediate",
    ]
    assert r.stability == 0.75
    report = build_report([r], mode="live", thresholds={"min_stability": 0.9})
    assert report["overall"]["unstable_cases"] == 1
    assert any("stability" in f for f in report["failures"])


async def test_single_run_has_full_stability() -> None:
    results, _ = await run_eval(load_cases()[:2], mode="replay")
    assert all(r.stability == 1.0 and r.samples == [] for r in results)
    assert summarise(results).stability is None
