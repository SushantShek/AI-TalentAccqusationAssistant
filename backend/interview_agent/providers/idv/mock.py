"""Mock IDV: passes unless the frames are tiny or identical-empty (lets tests force a retry)."""

from __future__ import annotations

import hashlib

from interview_agent.core.models import IdvResult, IdvVerdictKind
from interview_agent.providers.base import IdvProvider


class MockIdv(IdvProvider):
    name = "mock"

    def __init__(self, *, force_verdict: IdvVerdictKind | None = None) -> None:
        self._force = force_verdict

    async def verify(self, id_frame: bytes, selfie_frame: bytes, *, region: str) -> IdvResult:
        payload = hashlib.sha256(id_frame + b"|" + selfie_frame).hexdigest()
        if self._force is not None:
            verdict = self._force
        elif len(id_frame) < 64 or len(selfie_frame) < 64:
            verdict = IdvVerdictKind.NEEDS_REVIEW
        else:
            verdict = IdvVerdictKind.PASS
        codes = [] if verdict == IdvVerdictKind.PASS else ["image_quality_low"]
        return IdvResult(
            provider=self.name,
            verdict=verdict,
            reason_codes=codes,
            match_score=0.91 if verdict == IdvVerdictKind.PASS else 0.42,
            payload_hash=payload,
            raw={"mock": True, "region": region},
        )
