"""S3-compatible object store on boto3 (MinIO locally via ``endpoint_url``).

boto3 is synchronous, so every call runs in a worker thread with ``asyncio.to_thread``.
"""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any

from interview_agent.providers.base import ObjectStore, StoredObject


class S3ObjectStore(ObjectStore):
    name = "s3"

    def __init__(
        self,
        *,
        endpoint_url: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        default_region: str = "ap-south-1",
    ) -> None:
        import boto3
        from botocore.config import Config

        config = Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"} if endpoint_url else {},
            retries={"max_attempts": 3, "mode": "standard"},
            connect_timeout=5,
            read_timeout=30,
        )
        self._client: Any = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=default_region,
            config=config,
        )

    async def put(
        self, bucket: str, key: str, data: bytes, *, content_type: str = "application/octet-stream"
    ) -> StoredObject:
        checksum = hashlib.sha256(data).hexdigest()
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            Metadata={"sha256": checksum},
        )
        return StoredObject(
            bucket=bucket,
            key=key,
            size=len(data),
            content_type=content_type,
            checksum_sha256=checksum,
        )

    async def get(self, bucket: str, key: str) -> bytes:
        def _read() -> bytes:
            response = self._client.get_object(Bucket=bucket, Key=key)
            body: bytes = response["Body"].read()
            return body

        return await asyncio.to_thread(_read)

    async def exists(self, bucket: str, key: str) -> bool:
        from botocore.exceptions import ClientError

        def _head() -> bool:
            try:
                self._client.head_object(Bucket=bucket, Key=key)
            except ClientError as exc:
                code = str(exc.response.get("Error", {}).get("Code", ""))
                if code in {"404", "NoSuchKey", "NotFound"}:
                    return False
                raise
            return True

        return await asyncio.to_thread(_head)

    async def presign_get(self, bucket: str, key: str, *, expires_seconds: int = 300) -> str:
        url: str = await asyncio.to_thread(
            self._client.generate_presigned_url,
            "get_object",
            Params={"Bucket": bucket, "Key": key},
            ExpiresIn=expires_seconds,
        )
        return url

    async def delete(self, bucket: str, key: str) -> None:
        await asyncio.to_thread(self._client.delete_object, Bucket=bucket, Key=key)

    async def ensure_bucket(self, bucket: str) -> None:
        """Create the bucket when missing (dev/test convenience; prod buckets are Terraformed)."""
        from botocore.exceptions import ClientError

        def _ensure() -> None:
            try:
                self._client.head_bucket(Bucket=bucket)
            except ClientError:
                self._client.create_bucket(Bucket=bucket)

        await asyncio.to_thread(_ensure)
