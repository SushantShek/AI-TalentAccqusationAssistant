"""Application errors mapped to HTTP responses in :mod:`interview_agent.api.main`."""

from __future__ import annotations


class NotFoundError(Exception):
    def __init__(self, what: str = "resource") -> None:
        super().__init__(f"{what} not found")
        self.detail = f"{what} not found"


class ConflictError(Exception):
    def __init__(self, detail: str, *, blockers: list[str] | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.blockers = blockers or []


class ForbiddenError(Exception):
    def __init__(self, detail: str = "forbidden") -> None:
        super().__init__(detail)
        self.detail = detail
