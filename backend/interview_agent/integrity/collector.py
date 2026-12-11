"""Collects integrity flags from the detectors, dedupes them and hands them to the API.

Detectors may fire the same kind repeatedly for one underlying episode (the face monitor
samples every 2 s, the audio heuristics every 40 ms). The collector keeps one flag per
``(kind, window)``: a flag of a kind that already fired within ``min_gap_ms`` is dropped.
It never inspects or logs transcript text.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from interview_agent.core.models import IntegrityFlag, IntegrityFlagKind

log = logging.getLogger(__name__)

FlagPublisher = Callable[[IntegrityFlag], Awaitable[None]]


@dataclass
class IntegrityCollector:
    publish: FlagPublisher
    min_gap_ms: int = 10_000
    max_confidence: float = 0.7
    _last_by_kind: dict[IntegrityFlagKind, int] = field(default_factory=dict, init=False)
    accepted: int = field(default=0, init=False)
    dropped: int = field(default=0, init=False)

    async def submit(self, flag: IntegrityFlag) -> bool:
        """Forward ``flag`` unless the same kind fired within ``min_gap_ms``; True if kept."""
        last = self._last_by_kind.get(flag.kind)
        if last is not None and flag.start_ms - last < self.min_gap_ms and flag.end_ms >= last:
            self.dropped += 1
            return False
        if flag.confidence > self.max_confidence:
            flag = flag.model_copy(update={"confidence": self.max_confidence})
        details = dict(flag.details)
        details.setdefault("review_only", True)
        flag = flag.model_copy(update={"details": details})
        self._last_by_kind[flag.kind] = flag.start_ms
        self.accepted += 1
        log.info("integrity flag %s at %d-%d ms", flag.kind.value, flag.start_ms, flag.end_ms)
        await self.publish(flag)
        return True

    async def submit_many(self, flags: list[IntegrityFlag]) -> int:
        kept = 0
        for flag in flags:
            if await self.submit(flag):
                kept += 1
        return kept
