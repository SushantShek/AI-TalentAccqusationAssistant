"""In-house face-match IDV: embeddings of the ID photo and the selfie compared by cosine.

The embeddings come from the configured :class:`FaceDetector` (``embed``); with the
MediaPipe detector that is a landmark-geometry stand-in for ArcFace (see
``providers/face/mediapipe.py``), with the mock detector a deterministic pseudo-vector.
A document-region sanity check uses the face bounding box in the ID frame: the ID photo's
face must exist and be small relative to the frame (a face filling the frame means the
candidate showed their face, not a card).

Verdicts: similarity >= threshold and no sanity issue -> PASS; similarity below
``threshold - fail_margin`` -> FAIL; everything else -> NEEDS_REVIEW.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence

from interview_agent.core.models import IdvResult, IdvVerdictKind
from interview_agent.providers.base import Face, FaceDetector, IdvProvider


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _largest_area(faces: list[Face]) -> float:
    return max((f.width * f.height for f in faces), default=0.0)


class InHouseFaceMatchIdv(IdvProvider):
    name = "inhouse_facematch"

    def __init__(
        self,
        face_detector: FaceDetector,
        threshold: float = 0.62,
        *,
        fail_margin: float = 0.15,
        min_document_face_area: float = 0.002,
        max_document_face_area: float = 0.35,
    ) -> None:
        self._detector = face_detector
        self._threshold = threshold
        self._fail_margin = fail_margin
        self._min_area = min_document_face_area
        self._max_area = max_document_face_area

    async def verify(self, id_frame: bytes, selfie_frame: bytes, *, region: str) -> IdvResult:
        reasons: list[str] = []
        id_faces = await self._detector.detect(id_frame)
        selfie_faces = await self._detector.detect(selfie_frame)

        if not selfie_faces:
            reasons.append("selfie_no_face")
        elif len(selfie_faces) > 1:
            reasons.append("selfie_multiple_faces")
        if not id_faces:
            reasons.append("document_no_face")
        else:
            area = _largest_area(id_faces)
            if area > self._max_area:
                reasons.append("document_region_suspect")
            elif area < self._min_area:
                reasons.append("document_face_too_small")

        similarity: float | None = None
        if id_faces and selfie_faces:
            id_emb = await self._detector.embed(id_frame)
            selfie_emb = await self._detector.embed(selfie_frame)
            if id_emb is None or selfie_emb is None:
                reasons.append("embedding_unavailable")
            else:
                similarity = cosine_similarity(id_emb, selfie_emb)

        if similarity is None:
            verdict = IdvVerdictKind.NEEDS_REVIEW
        elif similarity < self._threshold - self._fail_margin:
            verdict = IdvVerdictKind.FAIL
            reasons.append("face_mismatch")
        elif similarity >= self._threshold and not reasons:
            verdict = IdvVerdictKind.PASS
        else:
            verdict = IdvVerdictKind.NEEDS_REVIEW
            if similarity < self._threshold:
                reasons.append("face_match_low_confidence")

        raw = {
            "detector": self._detector.name,
            "threshold": self._threshold,
            "similarity": similarity,
            "id_faces": len(id_faces),
            "selfie_faces": len(selfie_faces),
            "document_face_area": _largest_area(id_faces),
            "region": region,
        }
        return IdvResult(
            provider=self.name,
            verdict=verdict,
            reason_codes=sorted(set(reasons)),
            match_score=round(similarity, 4) if similarity is not None else None,
            payload_hash=hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest(),
            raw=raw,
        )
