"""Room recording with LiveKit Egress (room composite -> the region's recordings bucket).

The egress call is made through a small :class:`EgressBackend` protocol so the controller
is testable without LiveKit. :class:`LiveKitEgressBackend` uses ``livekit.api`` lazily; the
S3 upload target comes from settings (MinIO in dev). Because the egress service runs in
its own container, ``EGRESS_S3_ENDPOINT_URL`` may override the endpoint it should use
(for example ``http://minio:9000`` instead of ``http://localhost:9000``). If Egress is
unavailable the controller logs and the interview continues without a recording; on room
close it still posts an :class:`AgentRecordingIn` when an egress was started.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID

from interview_agent.api.schemas import AgentRecordingIn

if TYPE_CHECKING:
    from interview_agent.agent.api_client import AgentApiClient
    from interview_agent.agent.text_mode import SessionClock
    from interview_agent.config import Settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RecordingSpec:
    room_name: str
    bucket: str
    object_key: str
    region: str
    s3_endpoint: str | None
    access_key: str | None
    secret_key: str | None
    layout: str = "speaker"


@dataclass(frozen=True)
class EgressResult:
    egress_id: str
    filename: str | None = None
    duration_ms: int | None = None
    size: int | None = None


class EgressBackend(Protocol):
    async def start(self, spec: RecordingSpec) -> str: ...

    async def stop(self, egress_id: str) -> EgressResult: ...

    async def aclose(self) -> None: ...


def http_url(livekit_url: str) -> str:
    if livekit_url.startswith("wss://"):
        return "https://" + livekit_url[len("wss://") :]
    if livekit_url.startswith("ws://"):
        return "http://" + livekit_url[len("ws://") :]
    return livekit_url


class LiveKitEgressBackend:
    def __init__(self, *, url: str, api_key: str, api_secret: str) -> None:
        self._url = http_url(url)
        self._api_key = api_key
        self._api_secret = api_secret
        self._client: Any = None

    def _api(self) -> Any:
        if self._client is None:
            from livekit import api as lk_api

            self._client = lk_api.LiveKitAPI(
                url=self._url, api_key=self._api_key, api_secret=self._api_secret
            )
        return self._client

    async def start(self, spec: RecordingSpec) -> str:
        from livekit.protocol import egress as lk_egress

        s3 = lk_egress.S3Upload(
            access_key=spec.access_key or "",
            secret=spec.secret_key or "",
            region=spec.region,
            bucket=spec.bucket,
            endpoint=spec.s3_endpoint or "",
            force_path_style=bool(spec.s3_endpoint),
        )
        request = lk_egress.RoomCompositeEgressRequest(
            room_name=spec.room_name,
            layout=spec.layout,
            file_outputs=[
                lk_egress.EncodedFileOutput(
                    file_type=lk_egress.EncodedFileType.MP4, filepath=spec.object_key, s3=s3
                )
            ],
        )
        info = await self._api().egress.start_room_composite_egress(request)
        return str(info.egress_id)

    async def stop(self, egress_id: str) -> EgressResult:
        from livekit.protocol import egress as lk_egress

        info = await self._api().egress.stop_egress(
            lk_egress.StopEgressRequest(egress_id=egress_id)
        )
        files = list(getattr(info, "file_results", []) or [])
        if not files:
            return EgressResult(egress_id=egress_id)
        first = files[0]
        duration_ns = int(getattr(first, "duration", 0) or 0)
        return EgressResult(
            egress_id=egress_id,
            filename=getattr(first, "filename", None) or None,
            duration_ms=duration_ns // 1_000_000 if duration_ns else None,
            size=int(getattr(first, "size", 0) or 0) or None,
        )

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None


class RecordingController:
    def __init__(
        self,
        *,
        interview_id: UUID,
        room_name: str,
        region: str,
        settings: Settings,
        api: AgentApiClient,
        clock: SessionClock,
        backend: EgressBackend | None = None,
    ) -> None:
        self.interview_id = interview_id
        self.room_name = room_name
        self.region = region
        self.settings = settings
        self.api = api
        self.clock = clock
        self.backend: EgressBackend = backend or LiveKitEgressBackend(
            url=settings.livekit_url,
            api_key=settings.livekit_api_key,
            api_secret=settings.livekit_api_secret,
        )
        self.bucket = settings.recordings_bucket(region)
        self.object_key = f"interviews/{interview_id}/recording.mp4"
        self.egress_id: str | None = None
        self._started_ms: int | None = None
        self.posted: AgentRecordingIn | None = None

    def spec(self) -> RecordingSpec:
        return RecordingSpec(
            room_name=self.room_name,
            bucket=self.bucket,
            object_key=self.object_key,
            region=self.region,
            s3_endpoint=os.environ.get("EGRESS_S3_ENDPOINT_URL") or self.settings.s3_endpoint_url,
            access_key=self.settings.s3_access_key,
            secret_key=self.settings.s3_secret_key,
        )

    async def start(self) -> str | None:
        try:
            self.egress_id = await self.backend.start(self.spec())
        except Exception as exc:
            log.warning("egress unavailable (%s); continuing without recording", type(exc).__name__)
            self.egress_id = None
            return None
        self._started_ms = self.clock.now_ms()
        log.info("egress %s started for %s", self.egress_id, self.room_name)
        return self.egress_id

    async def stop(self) -> AgentRecordingIn | None:
        if self.egress_id is None:
            return None
        result: EgressResult | None = None
        try:
            result = await self.backend.stop(self.egress_id)
        except Exception as exc:
            log.warning("stopping egress %s failed: %s", self.egress_id, type(exc).__name__)
        finally:
            try:
                await self.backend.aclose()
            except Exception:
                log.debug("egress client close failed", exc_info=True)
        duration = result.duration_ms if result and result.duration_ms else None
        if duration is None and self._started_ms is not None:
            duration = max(0, self.clock.now_ms() - self._started_ms)
        payload = AgentRecordingIn(
            bucket=self.bucket,
            object_key=(result.filename if result and result.filename else self.object_key),
            duration_ms=duration,
            egress_id=self.egress_id,
        )
        try:
            await self.api.post_recording(payload)
            self.posted = payload
        except Exception as exc:
            log.warning("posting recording failed: %s", type(exc).__name__)
        return payload
