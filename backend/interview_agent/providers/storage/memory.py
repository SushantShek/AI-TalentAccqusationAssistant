"""In-memory object store for tests and credential-free dev."""

from __future__ import annotations

import hashlib

from interview_agent.providers.base import ObjectStore, StoredObject


class MemoryObjectStore(ObjectStore):
    name = "memory"

    def __init__(self) -> None:
        self._objects: dict[tuple[str, str], tuple[bytes, str]] = {}

    async def put(
        self, bucket: str, key: str, data: bytes, *, content_type: str = "application/octet-stream"
    ) -> StoredObject:
        self._objects[(bucket, key)] = (data, content_type)
        return StoredObject(
            bucket=bucket,
            key=key,
            size=len(data),
            content_type=content_type,
            checksum_sha256=hashlib.sha256(data).hexdigest(),
        )

    async def get(self, bucket: str, key: str) -> bytes:
        return self._objects[(bucket, key)][0]

    async def exists(self, bucket: str, key: str) -> bool:
        return (bucket, key) in self._objects

    async def presign_get(self, bucket: str, key: str, *, expires_seconds: int = 300) -> str:
        return f"memory://{bucket}/{key}?expires={expires_seconds}"

    async def delete(self, bucket: str, key: str) -> None:
        self._objects.pop((bucket, key), None)
