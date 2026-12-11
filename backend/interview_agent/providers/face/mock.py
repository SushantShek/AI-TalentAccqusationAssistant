"""Mock face detector: one centred face unless the frame carries a test marker."""

from __future__ import annotations

from interview_agent.providers.base import Face, FaceDetector


class MockFaceDetector(FaceDetector):
    name = "mock"

    async def detect(self, frame: bytes) -> list[Face]:
        if frame.startswith(b"NOFACE"):
            return []
        if frame.startswith(b"TWOFACES"):
            return [
                Face(x=0.2, y=0.3, width=0.2, height=0.3, confidence=0.98),
                Face(x=0.6, y=0.3, width=0.2, height=0.3, confidence=0.9),
            ]
        return [Face(x=0.4, y=0.3, width=0.2, height=0.3, confidence=0.99)]

    async def embed(self, frame: bytes) -> list[float] | None:
        # Deterministic pseudo-embedding so the in-house matcher can be tested.
        if frame.startswith(b"NOFACE"):
            return None
        seed = sum(frame[:64]) if frame else 0
        return [((seed * (i + 1)) % 97) / 97.0 for i in range(16)]
