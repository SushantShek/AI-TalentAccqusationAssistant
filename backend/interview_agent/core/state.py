"""Interview state machine (design doc section 5).

Two gates cannot be skipped: ID_CHECK precedes INTRO, and IN_REVIEW precedes PUBLISHED.
"""

from __future__ import annotations

from interview_agent.core.models import InterviewState as S

TRANSITIONS: dict[S, frozenset[S]] = {
    S.SCHEDULED: frozenset({S.LOBBY, S.ABORTED}),
    S.LOBBY: frozenset({S.ID_CHECK, S.ABORTED}),
    S.ID_CHECK: frozenset({S.INTRO, S.ABORTED}),
    S.INTRO: frozenset({S.QUESTIONING, S.ABORTED}),
    S.QUESTIONING: frozenset({S.CLOSING, S.ABORTED}),
    S.CLOSING: frozenset({S.ENDED, S.ABORTED}),
    S.ENDED: frozenset({S.GRADING}),
    S.GRADING: frozenset({S.IN_REVIEW}),
    S.IN_REVIEW: frozenset({S.PUBLISHED}),
    S.PUBLISHED: frozenset(),
    S.ABORTED: frozenset({S.GRADING}),  # partial grading of what was recorded
}

LIVE_STATES: frozenset[S] = frozenset({S.LOBBY, S.ID_CHECK, S.INTRO, S.QUESTIONING, S.CLOSING})
TERMINAL_STATES: frozenset[S] = frozenset({S.PUBLISHED})


class InvalidTransition(Exception):
    def __init__(self, current: S, target: S) -> None:
        super().__init__(f"cannot move interview from {current.value} to {target.value}")
        self.current = current
        self.target = target


def can_transition(current: S, target: S) -> bool:
    return target in TRANSITIONS[current]


def assert_transition(current: S, target: S) -> None:
    if not can_transition(current, target):
        raise InvalidTransition(current, target)


class InterviewStateMachine:
    """Small helper around the transition table; the engine and API both use it."""

    def __init__(self, state: S = S.SCHEDULED) -> None:
        self._state = state

    @property
    def state(self) -> S:
        return self._state

    def advance(self, target: S) -> S:
        assert_transition(self._state, target)
        self._state = target
        return self._state

    @property
    def is_live(self) -> bool:
        return self._state in LIVE_STATES
