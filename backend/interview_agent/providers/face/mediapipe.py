"""MediaPipe face detector (``vision`` extra: ``mediapipe`` + ``opencv-python-headless``).

``detect`` runs MediaPipe Face Detection (full-range model) on a JPEG/PNG frame and
returns relative bounding boxes. ``embed`` returns a 128-d vector built from Face Mesh
landmarks: 64 stable landmarks (face contour, eyes, brows, nose, mouth), centred on their
mean, scaled by the inter-ocular distance and L2-normalised. This is a *geometric*
stand-in for ArcFace so the in-house matcher has something to compare in the prototype;
it separates clearly different faces but is far less discriminative than a trained
identity embedding, so the match threshold must be re-tuned (and ArcFace/insightface
swapped in behind this same method) before any production use.

All heavy imports are lazy and the CPU work runs in a worker thread.
"""

from __future__ import annotations

import asyncio
import math
from typing import Any

import numpy as np

from interview_agent.providers.base import Face, FaceDetector

# Face Mesh landmark indices used for the geometric embedding (64 points -> 128 floats).
EMBED_LANDMARKS: tuple[int, ...] = (
    10,
    338,
    297,
    332,
    284,
    251,
    389,
    356,
    454,
    323,
    361,
    288,
    397,
    365,
    379,
    378,  # contour
    400,
    377,
    152,
    148,
    176,
    149,
    150,
    136,
    172,
    58,
    132,
    93,
    234,
    127,
    162,
    21,
    33,
    133,
    160,
    144,
    158,
    153,
    263,
    362,
    387,
    373,
    385,
    380,  # eyes
    70,
    63,
    105,
    66,
    107,
    336,
    296,
    334,
    293,
    300,  # brows
    1,
    2,
    98,
    327,
    168,  # nose
    61,
    291,
    13,
    14,
    0,  # mouth
)
LEFT_EYE_OUTER, RIGHT_EYE_OUTER = 33, 263


def landmarks_to_embedding(points: np.ndarray) -> list[float]:
    """Centre, scale by inter-ocular distance and flatten the chosen landmarks (x, y)."""
    pts = points[list(EMBED_LANDMARKS), :2].astype(np.float64)
    centre = pts.mean(axis=0)
    eye_l, eye_r = points[LEFT_EYE_OUTER, :2], points[RIGHT_EYE_OUTER, :2]
    scale = float(np.linalg.norm(eye_r - eye_l)) or 1.0
    vec = ((pts - centre) / scale).reshape(-1)
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec = vec / norm
    return [float(v) for v in vec]


class MediaPipeFaceDetector(FaceDetector):
    name = "mediapipe"

    def __init__(self, *, min_detection_confidence: float = 0.5, model_selection: int = 1) -> None:
        self._min_conf = min_detection_confidence
        self._model_selection = model_selection
        self._detector: Any | None = None
        self._mesh: Any | None = None
        self._lock = asyncio.Lock()

    # ---- lazy setup ---------------------------------------------------------------------

    def _mp(self) -> Any:
        try:
            import mediapipe as mp
        except ImportError as exc:  # pragma: no cover - depends on the extra
            raise RuntimeError("mediapipe is not installed; run `uv sync --extra vision`") from exc
        if not hasattr(mp, "solutions"):
            raise RuntimeError("this mediapipe build has no `solutions` API; pin mediapipe<0.10.22")
        return mp

    @staticmethod
    def _decode(frame: bytes) -> np.ndarray:
        """Decode JPEG/PNG bytes to an RGB uint8 array."""
        try:
            import cv2
        except ImportError:
            cv2 = None
        if cv2 is not None:
            arr = cv2.imdecode(np.frombuffer(frame, dtype=np.uint8), cv2.IMREAD_COLOR)
            if arr is None:
                raise ValueError("frame could not be decoded")
            rgb: np.ndarray = cv2.cvtColor(arr, cv2.COLOR_BGR2RGB)
            return rgb
        try:  # pragma: no cover - optional
            import io

            from PIL import Image

            return np.asarray(Image.open(io.BytesIO(frame)).convert("RGB"))
        except ImportError as exc:
            raise RuntimeError(
                "no image decoder available (install opencv-python-headless)"
            ) from exc

    async def _ensure(self) -> None:
        if self._detector is not None and self._mesh is not None:
            return
        async with self._lock:
            if self._detector is None:
                mp = self._mp()
                self._detector = mp.solutions.face_detection.FaceDetection(
                    model_selection=self._model_selection,
                    min_detection_confidence=self._min_conf,
                )
                self._mesh = mp.solutions.face_mesh.FaceMesh(
                    static_image_mode=True,
                    max_num_faces=1,
                    refine_landmarks=False,
                    min_detection_confidence=self._min_conf,
                )

    # ---- FaceDetector -------------------------------------------------------------------

    async def detect(self, frame: bytes) -> list[Face]:
        await self._ensure()
        rgb = await asyncio.to_thread(self._decode, frame)
        result = await asyncio.to_thread(self._detector.process, rgb)  # type: ignore[union-attr]
        faces: list[Face] = []
        for det in getattr(result, "detections", None) or []:
            box = det.location_data.relative_bounding_box
            score = float(det.score[0]) if det.score else 1.0
            faces.append(
                Face(
                    x=max(0.0, float(box.xmin)),
                    y=max(0.0, float(box.ymin)),
                    width=min(1.0, float(box.width)),
                    height=min(1.0, float(box.height)),
                    confidence=score,
                )
            )
        return faces

    async def embed(self, frame: bytes) -> list[float] | None:
        await self._ensure()
        rgb = await asyncio.to_thread(self._decode, frame)
        result = await asyncio.to_thread(self._mesh.process, rgb)  # type: ignore[union-attr]
        landmarks = getattr(result, "multi_face_landmarks", None)
        if not landmarks:
            return None
        pts = np.array([(lm.x, lm.y, lm.z) for lm in landmarks[0].landmark], dtype=np.float64)
        if pts.shape[0] <= max(EMBED_LANDMARKS) or any(map(math.isnan, pts[:, 0])):
            return None
        return landmarks_to_embedding(pts)
