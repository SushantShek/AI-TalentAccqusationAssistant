"""S3ObjectStore against MinIO; skipped unless the endpoint answers."""

from __future__ import annotations

import socket
from urllib.parse import urlsplit
from uuid import uuid4

import pytest

from interview_agent.config import Settings


def _minio_reachable(settings: Settings) -> bool:
    if not settings.s3_endpoint_url:
        return False
    parts = urlsplit(settings.s3_endpoint_url)
    try:
        with socket.create_connection(
            (parts.hostname or "localhost", parts.port or 9000), timeout=1
        ):
            return True
    except OSError:
        return False


@pytest.fixture
def minio_settings() -> Settings:
    settings = Settings()
    if not _minio_reachable(settings):
        pytest.skip(
            f"MinIO not reachable at {settings.s3_endpoint_url}; "
            "start it with `podman compose up -d minio`"
        )
    return settings


async def test_s3_roundtrip(minio_settings: Settings) -> None:
    from interview_agent.providers.storage.s3 import S3ObjectStore

    store = S3ObjectStore(
        endpoint_url=minio_settings.s3_endpoint_url,
        access_key=minio_settings.s3_access_key,
        secret_key=minio_settings.s3_secret_key,
        default_region=minio_settings.default_region,
    )
    bucket = minio_settings.s3_uploads_bucket
    await store.ensure_bucket(bucket)
    key = f"tests/{uuid4()}.txt"
    stored = await store.put(bucket, key, b"hello", content_type="text/plain")
    assert stored.size == 5 and stored.content_type == "text/plain"
    assert (
        stored.checksum_sha256 == "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
    )
    assert await store.exists(bucket, key)
    assert await store.get(bucket, key) == b"hello"
    url = await store.presign_get(bucket, key, expires_seconds=120)
    assert key in url and "X-Amz-Expires=120" in url
    await store.delete(bucket, key)
    assert not await store.exists(bucket, key)


def test_s3_store_constructs_without_network() -> None:
    from interview_agent.providers.storage.s3 import S3ObjectStore

    store = S3ObjectStore(endpoint_url="http://localhost:9", access_key="a", secret_key="b")
    assert store.name == "s3"
