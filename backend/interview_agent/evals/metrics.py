"""Agreement metrics between model topic grades and human reference grades.

Grades are ordinal (Beginner < Intermediate < High Intermediate < Advanced), so exact
agreement alone hides the thing that matters: how far off, and in which direction. The
summary reports exact and within-one agreement, mean absolute error, signed bias
(positive = the model is more lenient than the human) and a confusion matrix, overall
and per band / tag.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from typing import Any

from interview_agent.core.levels import Grade

GRADE_ORDER: tuple[Grade, ...] = (
    Grade.BEGINNER,
    Grade.INTERMEDIATE,
    Grade.HIGH_INTERMEDIATE,
    Grade.ADVANCED,
    Grade.NOT_ENOUGH_EVIDENCE,
)
_RANK: dict[Grade, int] = {
    Grade.BEGINNER: 1,
    Grade.INTERMEDIATE: 2,
    Grade.HIGH_INTERMEDIATE: 3,
    Grade.ADVANCED: 4,
}


@dataclass(slots=True)
class CaseResult:
    case_id: str
    band: str
    tags: list[str]
    expected: Grade
    predicted: Grade | None  # None when the grader raised
    error: str | None = None
    notes: str = ""
    known_issue: str | None = None
    #: Grades from each repeated run (empty for a single run); ``predicted`` is the mode.
    samples: list[Grade | None] = field(default_factory=list)

    @property
    def exact(self) -> bool:
        return self.predicted is self.expected

    @property
    def distance(self) -> int | None:
        """Signed steps predicted - expected; None when either side has no ordinal rank."""
        if self.predicted is None:
            return None
        a, b = _RANK.get(self.predicted), _RANK.get(self.expected)
        if a is None or b is None:
            return None
        return a - b

    @property
    def stability(self) -> float:
        """Share of repeated runs that produced the reported (most common) grade."""
        if len(self.samples) < 2:
            return 1.0
        return Counter(self.samples).most_common(1)[0][1] / len(self.samples)

    @property
    def within_one(self) -> bool:
        if self.exact:
            return True
        d = self.distance
        return d is not None and abs(d) <= 1


@dataclass(slots=True)
class Summary:
    n: int = 0
    errors: int = 0
    exact: float = 0.0
    within_one: float = 0.0
    mean_abs_error: float | None = None
    bias: float | None = None  # signed mean; > 0 lenient, < 0 strict
    off_by_two_or_more: int = 0
    stability: float | None = None  # mean per-case stability over repeated runs
    unstable_cases: int = 0  # cases whose repeated runs disagreed
    nee_agreement: float | None = None  # on cases where a human said Not enough evidence
    confusion: dict[str, dict[str, int]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def summarise(results: Iterable[CaseResult]) -> Summary:
    rs = list(results)
    out = Summary(n=len(rs), errors=sum(1 for r in rs if r.predicted is None))
    if not rs:
        return out
    out.exact = sum(r.exact for r in rs) / len(rs)
    out.within_one = sum(r.within_one for r in rs) / len(rs)
    dists = [d for r in rs if (d := r.distance) is not None]
    if dists:
        out.mean_abs_error = sum(abs(d) for d in dists) / len(dists)
        out.bias = sum(dists) / len(dists)
    out.off_by_two_or_more = sum(1 for d in dists if abs(d) >= 2)
    repeated = [r for r in rs if len(r.samples) > 1]
    if repeated:
        out.stability = sum(r.stability for r in repeated) / len(repeated)
        out.unstable_cases = sum(1 for r in repeated if r.stability < 1.0)
    nee = [r for r in rs if r.expected is Grade.NOT_ENOUGH_EVIDENCE]
    if nee:
        out.nee_agreement = sum(r.exact for r in nee) / len(nee)
    confusion: dict[str, dict[str, int]] = {
        g.value: {p.value: 0 for p in GRADE_ORDER} for g in GRADE_ORDER
    }
    for r in rs:
        if r.predicted is not None:
            confusion[r.expected.value][r.predicted.value] += 1
    out.confusion = confusion
    return out


def summarise_by(results: Iterable[CaseResult], key: str) -> dict[str, Summary]:
    """Group by ``band`` or ``tag`` and summarise each group."""
    groups: dict[str, list[CaseResult]] = defaultdict(list)
    for r in results:
        if key == "band":
            groups[r.band].append(r)
        elif key == "tag":
            for t in r.tags:
                groups[t].append(r)
        else:
            raise ValueError(f"unknown grouping {key!r}")
    return {k: summarise(v) for k, v in sorted(groups.items())}


def check_thresholds(summary: Summary, thresholds: dict[str, float]) -> list[str]:
    """Return human-readable gate failures (empty = pass)."""
    failures: list[str] = []
    if summary.errors > thresholds.get("max_errors", 0):
        failures.append(f"{summary.errors} case(s) raised (max {thresholds.get('max_errors', 0)})")
    if summary.exact < thresholds.get("min_exact", 0.0):
        failures.append(f"exact agreement {summary.exact:.2f} < {thresholds['min_exact']:.2f}")
    if summary.within_one < thresholds.get("min_within_one", 0.0):
        failures.append(
            f"within-one agreement {summary.within_one:.2f} < {thresholds['min_within_one']:.2f}"
        )
    if summary.off_by_two_or_more > thresholds.get("max_off_by_two", 0):
        failures.append(
            f"{summary.off_by_two_or_more} case(s) off by two or more steps "
            f"(max {thresholds.get('max_off_by_two', 0)})"
        )
    max_bias = thresholds.get("max_abs_bias")
    if max_bias is not None and summary.bias is not None and abs(summary.bias) > max_bias:
        direction = "lenient" if summary.bias > 0 else "strict"
        failures.append(f"bias {summary.bias:+.2f} ({direction}) exceeds +/-{max_bias:.2f}")
    min_stab = thresholds.get("min_stability")
    if min_stab is not None and summary.stability is not None and summary.stability < min_stab:
        failures.append(
            f"stability {summary.stability:.2f} < {min_stab:.2f} "
            f"({summary.unstable_cases} unstable case(s))"
        )
    min_nee = thresholds.get("min_nee_agreement")
    if (
        min_nee is not None
        and summary.nee_agreement is not None
        and summary.nee_agreement < min_nee
    ):
        failures.append(
            f"not-enough-evidence agreement {summary.nee_agreement:.2f} < {min_nee:.2f}"
        )
    return failures
