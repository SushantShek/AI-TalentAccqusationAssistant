from __future__ import annotations

import struct
from uuid import uuid4

import numpy as np
import pytest

from interview_agent.agent.frames import downscale, encode_frame, encode_jpeg, encode_png
from interview_agent.agent.redis_checkpoint import (
    MemoryCheckpointStore,
    RedisCheckpointStore,
    checkpoint_key,
)
from interview_agent.core.models import Checkpoint, InterviewState


def _gradient(h: int, w: int) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w]
    return np.stack(
        [xx * 255 // max(w, 1), yy * 255 // max(h, 1), (xx + yy) % 256], axis=-1
    ).astype(np.uint8)


def test_encode_jpeg_is_valid_jfif_with_dimensions():
    rgb = _gradient(37, 53)
    data = encode_jpeg(rgb, quality=80)
    assert data[:2] == b"\xff\xd8" and data[-2:] == b"\xff\xd9"
    assert data[2:4] == b"\xff\xe0" and data[6:11] == b"JFIF\x00"
    sof = data.index(b"\xff\xc0")
    precision, height, width, comps = struct.unpack(">BHHB", data[sof + 4 : sof + 10])
    assert (precision, height, width, comps) == (8, 37, 53, 3)
    # entropy-coded data never contains an unstuffed 0xFF marker before EOI
    sos = data.index(b"\xff\xda")
    scan = data[sos + 14 : -2]
    assert b"\xff\xd9" not in scan and all(
        scan[i + 1] == 0 for i in range(len(scan) - 1) if scan[i] == 0xFF
    )


def test_encode_png_and_fallback_and_downscale():
    rgb = _gradient(10, 12)
    png = encode_png(rgb)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and b"IHDR" in png and b"IEND" in png
    big = _gradient(720, 1280)
    small = downscale(big, 640)
    assert small.shape[1] <= 640 and small.shape[2] == 3
    frame = encode_frame(big)
    assert frame.ext == "jpg" and frame.content_type == "image/jpeg"
    with pytest.raises(ValueError):
        encode_jpeg(np.zeros((0, 0, 3), dtype=np.uint8))


class FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, tuple[str, int | None]] = {}

    async def get(self, key: str):
        return self.store.get(key, (None, None))[0]

    async def set(self, key: str, value: str, ex: int | None = None):
        self.store[key] = (value, ex)

    async def delete(self, key: str):
        self.store.pop(key, None)

    async def aclose(self):
        pass


@pytest.mark.asyncio
async def test_redis_checkpoint_roundtrip():
    iid = uuid4()
    redis = FakeRedis()
    store = RedisCheckpointStore(client=redis, ttl_seconds=60)
    assert await store.load(iid) is None
    cp = Checkpoint(
        interview_id=iid, state=InterviewState.QUESTIONING, plan_version=2, item_index=1, level=3
    )
    await store.save(cp)
    assert checkpoint_key(iid) == f"interview:{iid}:checkpoint"
    assert redis.store[checkpoint_key(iid)][1] == 60
    loaded = await store.load(iid)
    assert loaded is not None and loaded.level == 3 and loaded.state is InterviewState.QUESTIONING
    await store.clear(iid)
    assert await store.load(iid) is None
    redis.store[checkpoint_key(iid)] = ("not json", None)
    assert await store.load(iid) is None
    await store.aclose()

    memory = MemoryCheckpointStore()
    await memory.save(cp)
    assert (await memory.load(iid)) == cp.model_copy()
    await memory.clear(iid)
    assert await memory.load(iid) is None
