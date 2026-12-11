"""Primary/secondary IDV composition (design doc section 11, step 3).

* primary PASS or FAIL -> returned as is;
* primary NEEDS_REVIEW or error -> the secondary runs;
* primary errored -> the secondary's result is returned;
* both ran and agree -> that verdict with merged reason codes;
* both ran and disagree -> NEEDS_REVIEW with merged reason codes and ``providers_disagree``.
"""

from __future__ import annotations

import hashlib
import logging

from interview_agent.core.models import IdvResult, IdvVerdictKind
from interview_agent.providers.base import IdvProvider

log = logging.getLogger(__name__)


class FallbackIdv(IdvProvider):
    name = "fallback"

    def __init__(self, primary: IdvProvider, secondary: IdvProvider) -> None:
        self._primary = primary
        self._secondary = secondary
        self.name = f"{primary.name}+{secondary.name}"

    async def verify(self, id_frame: bytes, selfie_frame: bytes, *, region: str) -> IdvResult:
        primary: IdvResult | None
        try:
            primary = await self._primary.verify(id_frame, selfie_frame, region=region)
        except Exception as exc:
            log.warning(
                "primary idv provider %s failed: %s", self._primary.name, type(exc).__name__
            )
            primary = None
        if primary is not None and primary.verdict is not IdvVerdictKind.NEEDS_REVIEW:
            return primary

        try:
            secondary = await self._secondary.verify(id_frame, selfie_frame, region=region)
        except Exception as exc:
            log.warning(
                "secondary idv provider %s failed: %s", self._secondary.name, type(exc).__name__
            )
            if primary is not None:
                return primary.model_copy(
                    update={"reason_codes": [*primary.reason_codes, "secondary_provider_error"]}
                )
            raise

        if primary is None:
            return secondary

        codes = sorted(set(primary.reason_codes) | set(secondary.reason_codes))
        if secondary.verdict is primary.verdict:
            verdict = primary.verdict
        else:
            verdict = IdvVerdictKind.NEEDS_REVIEW
            codes.append("providers_disagree")
        combined_hash = hashlib.sha256(
            f"{primary.payload_hash}|{secondary.payload_hash}".encode()
        ).hexdigest()
        return IdvResult(
            provider=self.name,
            verdict=verdict,
            reason_codes=codes,
            match_score=secondary.match_score
            if secondary.match_score is not None
            else primary.match_score,
            payload_hash=combined_hash,
            raw={"primary": primary.raw, "secondary": secondary.raw},
        )
