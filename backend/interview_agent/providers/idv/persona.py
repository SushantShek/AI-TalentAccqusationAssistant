"""Persona identity verification adapter.

Flow (JSON:API over HTTPS, ``Authorization: Bearer <api key>``):

1. ``POST /inquiries`` with the account's inquiry template id creates an inquiry.
2. ``POST /verification/government-ids`` + ``/submit`` uploads the ID frame;
   ``POST /verification/selfies`` + ``/submit`` uploads the selfie frame.
3. ``GET /inquiries/{id}`` is polled until the inquiry leaves ``pending`` or the timeout
   elapses (ID step budget is three minutes; default poll timeout 90 s).

Statuses map to :class:`IdvVerdictKind`: ``approved``/``completed`` -> PASS,
``declined``/``failed`` -> FAIL, anything else (``needs_review``, ``expired``, timeout)
-> NEEDS_REVIEW. Reason codes are the names of included verification checks that did not
pass. ``payload_hash`` is the sha256 of the final vendor JSON; ``raw`` stays in memory only
(the model excludes it from serialisation). Endpoint paths follow Persona's public API; the
template id and the verification attribute names must be confirmed against the account's
inquiry template before go-live.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import time
from typing import Any

import httpx

from interview_agent.core.models import IdvResult, IdvVerdictKind
from interview_agent.providers.base import IdvProvider

log = logging.getLogger(__name__)

PERSONA_BASE_URL = "https://withpersona.com/api/v1"
PERSONA_VERSION = "2023-01-05"

_PASS = {"approved", "completed", "passed", "confirmed"}
_FAIL = {"declined", "failed"}
_TERMINAL = _PASS | _FAIL | {"needs_review", "expired", "canceled", "requires_retry"}


def map_persona_status(status: str | None) -> IdvVerdictKind:
    s = (status or "").lower()
    if s in _PASS:
        return IdvVerdictKind.PASS
    if s in _FAIL:
        return IdvVerdictKind.FAIL
    return IdvVerdictKind.NEEDS_REVIEW


def persona_reason_codes(payload: dict[str, Any]) -> list[str]:
    codes: list[str] = []
    for item in payload.get("included") or []:
        attrs = item.get("attributes") or {}
        for check in attrs.get("checks") or []:
            name, status = check.get("name"), (check.get("status") or "").lower()
            if name and status not in {"passed", "not_applicable", ""}:
                codes.append(str(name))
    return sorted(set(codes))


def payload_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


class PersonaIdv(IdvProvider):
    name = "persona"

    def __init__(
        self,
        api_key: str | None,
        *,
        template_id: str | None = None,
        base_url: str = PERSONA_BASE_URL,
        poll_interval_s: float = 2.0,
        timeout_s: float = 90.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._template_id = template_id or "itmpl_default"
        self._base_url = base_url.rstrip("/")
        self._poll_interval_s = poll_interval_s
        self._timeout_s = timeout_s
        self._http = http_client

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Persona-Version": PERSONA_VERSION,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    async def verify(self, id_frame: bytes, selfie_frame: bytes, *, region: str) -> IdvResult:
        if not self._api_key:
            raise RuntimeError("PERSONA_API_KEY is not set")
        client = self._http or httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0))
        try:
            inquiry = await self._post(
                client,
                "/inquiries",
                {"data": {"attributes": {"inquiry-template-id": self._template_id}}},
            )
            inquiry_id = inquiry["data"]["id"]
            await self._submit_verification(
                client, "government-ids", inquiry_id, {"front-photo": id_frame}
            )
            await self._submit_verification(
                client, "selfies", inquiry_id, {"center-photo": selfie_frame}
            )
            final = await self._poll(client, inquiry_id)
        finally:
            if self._http is None:
                await client.aclose()
        status = ((final.get("data") or {}).get("attributes") or {}).get("status")
        verdict = map_persona_status(status)
        codes = persona_reason_codes(final)
        if verdict is IdvVerdictKind.NEEDS_REVIEW and final.get("_timed_out"):
            codes.append("provider_timeout")
        return IdvResult(
            provider=self.name,
            verdict=verdict,
            reason_codes=codes,
            match_score=_persona_match_score(final),
            payload_hash=payload_hash(final),
            raw=final,
        )

    async def _post(self, client: httpx.AsyncClient, path: str, body: dict[str, Any]) -> Any:
        resp = await client.post(f"{self._base_url}{path}", headers=self._headers(), json=body)
        resp.raise_for_status()
        return resp.json()

    async def _submit_verification(
        self, client: httpx.AsyncClient, kind: str, inquiry_id: str, photos: dict[str, bytes]
    ) -> None:
        created = await self._post(
            client,
            f"/verification/{kind}",
            {"data": {"attributes": {"inquiry-id": inquiry_id}}},
        )
        verification_id = created["data"]["id"]
        attributes = {
            key: {"data": base64.b64encode(data).decode("ascii"), "filename": f"{key}.jpg"}
            for key, data in photos.items()
        }
        await self._post(
            client,
            f"/verification/{kind}/{verification_id}/submit",
            {"data": {"attributes": attributes}},
        )

    async def _poll(self, client: httpx.AsyncClient, inquiry_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + self._timeout_s
        last: dict[str, Any] = {}
        while True:
            resp = await client.get(
                f"{self._base_url}/inquiries/{inquiry_id}",
                headers=self._headers(),
                params={"include": "verifications"},
            )
            resp.raise_for_status()
            last = resp.json()
            status = ((last.get("data") or {}).get("attributes") or {}).get("status", "")
            if str(status).lower() in _TERMINAL:
                return last
            if time.monotonic() >= deadline:
                last["_timed_out"] = True
                return last
            await asyncio.sleep(self._poll_interval_s)


def _persona_match_score(payload: dict[str, Any]) -> float | None:
    for item in payload.get("included") or []:
        attrs = item.get("attributes") or {}
        for key in ("selfie-similarity-score", "similarity-score", "match-score"):
            if key in attrs and attrs[key] is not None:
                try:
                    return float(attrs[key])
                except (TypeError, ValueError):
                    return None
    return None
