"""Onfido identity verification adapter.

Flow (``Authorization: Token token=<api token>``, regional API host):

1. ``POST /applicants`` with placeholder names (no candidate PII leaves the worker).
2. ``POST /documents`` (ID frame, multipart) and ``POST /live_photos`` (selfie frame).
3. ``POST /checks`` with the ``document`` and ``facial_similarity_photo`` reports.
4. ``GET /checks/{id}`` polled until ``status == complete`` or the timeout elapses, then
   ``GET /reports?check_id=`` for breakdown reason codes.

``result`` maps as ``clear`` -> PASS, ``consider`` -> NEEDS_REVIEW, with a document
``sub_result`` of ``rejected``/``caution`` or an ``unidentified`` report -> FAIL. Reason
codes are the breakdown keys whose result is not ``clear``. ``payload_hash`` is the sha256
of the final vendor JSON; ``raw`` stays in memory. Onfido hosts data in EU, US or CA; the
interview region selects the host (``ap-south-1`` defaults to EU).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from typing import Any

import httpx

from interview_agent.core.models import IdvResult, IdvVerdictKind
from interview_agent.providers.base import IdvProvider

log = logging.getLogger(__name__)

ONFIDO_HOSTS = {
    "eu": "https://api.eu.onfido.com/v3.6",
    "us": "https://api.us.onfido.com/v3.6",
    "ca": "https://api.ca.onfido.com/v3.6",
}
REGION_TO_ONFIDO = {"eu-central-1": "eu", "us-east-1": "us", "ap-south-1": "eu"}
REPORT_NAMES = ["document", "facial_similarity_photo"]


def onfido_host_for_region(region: str) -> str:
    return ONFIDO_HOSTS[REGION_TO_ONFIDO.get(region, "eu")]


def map_onfido_result(check: dict[str, Any], reports: list[dict[str, Any]]) -> IdvVerdictKind:
    result = (check.get("result") or "").lower()
    for report in reports:
        r = (report.get("result") or "").lower()
        sub = (report.get("sub_result") or "").lower()
        if r == "unidentified" or sub in {"rejected", "caution"}:
            return IdvVerdictKind.FAIL
    if result == "clear":
        return IdvVerdictKind.PASS
    return IdvVerdictKind.NEEDS_REVIEW


def onfido_reason_codes(reports: list[dict[str, Any]]) -> list[str]:
    codes: list[str] = []
    for report in reports:
        name = report.get("name", "report")
        if (report.get("result") or "").lower() == "clear":
            continue
        breakdown = report.get("breakdown") or {}
        found = False
        for key, value in breakdown.items():
            res = (value or {}).get("result")
            if res and str(res).lower() != "clear":
                codes.append(f"{name}.{key}")
                found = True
        if not found:
            codes.append(f"{name}.{report.get('sub_result') or report.get('result') or 'consider'}")
    return sorted(set(codes))


def payload_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


class OnfidoIdv(IdvProvider):
    name = "onfido"

    def __init__(
        self,
        api_token: str | None,
        *,
        document_type: str = "national_identity_card",
        base_url: str | None = None,
        poll_interval_s: float = 2.0,
        timeout_s: float = 90.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_token = api_token
        self._document_type = document_type
        self._base_url = base_url
        self._poll_interval_s = poll_interval_s
        self._timeout_s = timeout_s
        self._http = http_client

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Token token={self._api_token}", "Accept": "application/json"}

    async def verify(self, id_frame: bytes, selfie_frame: bytes, *, region: str) -> IdvResult:
        if not self._api_token:
            raise RuntimeError("ONFIDO_API_TOKEN is not set")
        base = (self._base_url or onfido_host_for_region(region)).rstrip("/")
        client = self._http or httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0))
        try:
            applicant = await self._json(
                client.post(
                    f"{base}/applicants",
                    headers=self._headers(),
                    json={"first_name": "Interview", "last_name": "Candidate"},
                )
            )
            applicant_id = applicant["id"]
            await self._json(
                client.post(
                    f"{base}/documents",
                    headers=self._headers(),
                    data={
                        "applicant_id": applicant_id,
                        "type": self._document_type,
                        "side": "front",
                    },
                    files={"file": ("id.jpg", id_frame, "image/jpeg")},
                )
            )
            await self._json(
                client.post(
                    f"{base}/live_photos",
                    headers=self._headers(),
                    data={"applicant_id": applicant_id},
                    files={"file": ("selfie.jpg", selfie_frame, "image/jpeg")},
                )
            )
            check = await self._json(
                client.post(
                    f"{base}/checks",
                    headers=self._headers(),
                    json={"applicant_id": applicant_id, "report_names": REPORT_NAMES},
                )
            )
            check, timed_out = await self._poll(client, base, check)
            reports: list[dict[str, Any]] = []
            if not timed_out:
                listing = await self._json(
                    client.get(
                        f"{base}/reports", headers=self._headers(), params={"check_id": check["id"]}
                    )
                )
                reports = list(listing.get("reports") or [])
        finally:
            if self._http is None:
                await client.aclose()
        final: dict[str, Any] = {"check": check, "reports": reports, "timed_out": timed_out}
        if timed_out:
            verdict = IdvVerdictKind.NEEDS_REVIEW
            codes = ["provider_timeout"]
        else:
            verdict = map_onfido_result(check, reports)
            codes = onfido_reason_codes(reports)
        return IdvResult(
            provider=self.name,
            verdict=verdict,
            reason_codes=codes,
            match_score=_onfido_match_score(reports),
            payload_hash=payload_hash(final),
            raw=final,
        )

    async def _json(self, awaitable: Any) -> Any:
        resp = await awaitable
        resp.raise_for_status()
        return resp.json()

    async def _poll(
        self, client: httpx.AsyncClient, base: str, check: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        deadline = time.monotonic() + self._timeout_s
        while (check.get("status") or "").lower() != "complete":
            if time.monotonic() >= deadline:
                return check, True
            await asyncio.sleep(self._poll_interval_s)
            check = await self._json(
                client.get(f"{base}/checks/{check['id']}", headers=self._headers())
            )
        return check, False


def _onfido_match_score(reports: list[dict[str, Any]]) -> float | None:
    for report in reports:
        if report.get("name", "").startswith("facial_similarity"):
            props = report.get("properties") or {}
            score = props.get("score")
            if score is not None:
                try:
                    return float(score)
                except (TypeError, ValueError):
                    return None
    return None
