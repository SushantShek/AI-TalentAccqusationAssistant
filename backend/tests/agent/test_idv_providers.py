from __future__ import annotations

import httpx
import pytest

from interview_agent.core.models import IdvResult, IdvVerdictKind
from interview_agent.providers.base import Face, FaceDetector, IdvProvider
from interview_agent.providers.face.mock import MockFaceDetector
from interview_agent.providers.idv.fallback import FallbackIdv
from interview_agent.providers.idv.inhouse import InHouseFaceMatchIdv, cosine_similarity
from interview_agent.providers.idv.onfido import (
    OnfidoIdv,
    map_onfido_result,
    onfido_host_for_region,
    onfido_reason_codes,
)
from interview_agent.providers.idv.persona import PersonaIdv, map_persona_status

FRAME_A = bytes(range(64)) * 4
FRAME_B = bytes(reversed(range(64))) * 4


class ScriptedDetector(FaceDetector):
    name = "scripted"

    def __init__(self, faces: dict[bytes, list[Face]], embeddings: dict[bytes, list[float] | None]):
        self._faces = faces
        self._emb = embeddings

    async def detect(self, frame: bytes) -> list[Face]:
        return self._faces[frame]

    async def embed(self, frame: bytes) -> list[float] | None:
        return self._emb[frame]


class ScriptedIdv(IdvProvider):
    def __init__(
        self, name: str, verdict: IdvVerdictKind | None, codes=(), error: Exception | None = None
    ):
        self.name = name
        self._verdict = verdict
        self._codes = list(codes)
        self._error = error
        self.calls = 0

    async def verify(self, id_frame: bytes, selfie_frame: bytes, *, region: str) -> IdvResult:
        self.calls += 1
        if self._error:
            raise self._error
        assert self._verdict is not None
        return IdvResult(
            provider=self.name,
            verdict=self._verdict,
            reason_codes=self._codes,
            payload_hash=f"h-{self.name}",
        )


# ---- in-house ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_inhouse_pass_with_identical_embeddings():
    idv = InHouseFaceMatchIdv(MockFaceDetector(), threshold=0.62)
    result = await idv.verify(FRAME_A, FRAME_A, region="ap-south-1")
    assert result.verdict is IdvVerdictKind.PASS
    assert result.match_score == 1.0
    assert result.provider == "inhouse_facematch"
    assert len(result.payload_hash) == 64
    assert "similarity" in result.raw and result.model_dump().get("raw") is None


@pytest.mark.asyncio
async def test_inhouse_needs_review_without_selfie_face():
    idv = InHouseFaceMatchIdv(MockFaceDetector(), threshold=0.62)
    result = await idv.verify(FRAME_A, b"NOFACE" + FRAME_A, region="ap-south-1")
    assert result.verdict is IdvVerdictKind.NEEDS_REVIEW
    assert "selfie_no_face" in result.reason_codes
    assert result.match_score is None


@pytest.mark.asyncio
async def test_inhouse_fail_and_document_region_check():
    small = Face(x=0.4, y=0.4, width=0.1, height=0.15)
    huge = Face(x=0.1, y=0.1, width=0.8, height=0.8)
    detector = ScriptedDetector(
        faces={b"id": [small], b"selfie": [small], b"close": [huge]},
        embeddings={b"id": [1.0, 0.0, 0.0], b"selfie": [0.0, 1.0, 0.0], b"close": [1.0, 0.0, 0.0]},
    )
    idv = InHouseFaceMatchIdv(detector, threshold=0.62, fail_margin=0.15)
    result = await idv.verify(b"id", b"selfie", region="eu-central-1")
    assert result.verdict is IdvVerdictKind.FAIL and "face_mismatch" in result.reason_codes

    suspect = await idv.verify(b"close", b"selfie", region="eu-central-1")
    assert suspect.verdict is IdvVerdictKind.FAIL  # orthogonal embeddings dominate
    assert "document_region_suspect" in suspect.reason_codes

    detector2 = ScriptedDetector(
        faces={b"id": [huge], b"selfie": [small]},
        embeddings={b"id": [1.0, 0.0], b"selfie": [1.0, 0.0]},
    )
    review = await InHouseFaceMatchIdv(detector2, threshold=0.62).verify(
        b"id", b"selfie", region="x"
    )
    assert review.verdict is IdvVerdictKind.NEEDS_REVIEW
    assert review.reason_codes == ["document_region_suspect"]
    assert cosine_similarity([1, 0], [0, 1]) == 0.0


# ---- fallback ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fallback_primary_pass_or_fail_is_final():
    secondary = ScriptedIdv("b", IdvVerdictKind.PASS)
    result = await FallbackIdv(ScriptedIdv("a", IdvVerdictKind.PASS), secondary).verify(
        b"1", b"2", region="r"
    )
    assert result.verdict is IdvVerdictKind.PASS and result.provider == "a"
    assert secondary.calls == 0
    result = await FallbackIdv(ScriptedIdv("a", IdvVerdictKind.FAIL), secondary).verify(
        b"1", b"2", region="r"
    )
    assert result.verdict is IdvVerdictKind.FAIL and secondary.calls == 0


@pytest.mark.asyncio
async def test_fallback_runs_secondary_on_needs_review_and_error():
    primary = ScriptedIdv("a", IdvVerdictKind.NEEDS_REVIEW, codes=["blur"])
    secondary = ScriptedIdv("b", IdvVerdictKind.PASS)
    result = await FallbackIdv(primary, secondary).verify(b"1", b"2", region="r")
    assert result.verdict is IdvVerdictKind.NEEDS_REVIEW
    assert "providers_disagree" in result.reason_codes and "blur" in result.reason_codes
    assert result.provider == "a+b" and secondary.calls == 1

    both = await FallbackIdv(
        ScriptedIdv("a", IdvVerdictKind.NEEDS_REVIEW, codes=["x"]),
        ScriptedIdv("b", IdvVerdictKind.NEEDS_REVIEW, codes=["y"]),
    ).verify(b"1", b"2", region="r")
    assert both.verdict is IdvVerdictKind.NEEDS_REVIEW and both.reason_codes == ["x", "y"]

    errored = await FallbackIdv(
        ScriptedIdv("a", None, error=RuntimeError("down")), ScriptedIdv("b", IdvVerdictKind.FAIL)
    ).verify(b"1", b"2", region="r")
    assert errored.verdict is IdvVerdictKind.FAIL and errored.provider == "b"

    kept = await FallbackIdv(
        ScriptedIdv("a", IdvVerdictKind.NEEDS_REVIEW),
        ScriptedIdv("b", None, error=RuntimeError("down")),
    ).verify(b"1", b"2", region="r")
    assert (
        kept.verdict is IdvVerdictKind.NEEDS_REVIEW
        and "secondary_provider_error" in kept.reason_codes
    )


# ---- vendor mappings ------------------------------------------------------------------------


def test_vendor_status_mappings():
    assert map_persona_status("approved") is IdvVerdictKind.PASS
    assert map_persona_status("declined") is IdvVerdictKind.FAIL
    assert map_persona_status("needs_review") is IdvVerdictKind.NEEDS_REVIEW
    assert map_persona_status(None) is IdvVerdictKind.NEEDS_REVIEW
    assert map_onfido_result({"result": "clear"}, []) is IdvVerdictKind.PASS
    assert (
        map_onfido_result({"result": "consider"}, [{"result": "consider"}])
        is IdvVerdictKind.NEEDS_REVIEW
    )
    assert (
        map_onfido_result(
            {"result": "consider"}, [{"result": "consider", "sub_result": "rejected"}]
        )
        is IdvVerdictKind.FAIL
    )
    codes = onfido_reason_codes(
        [
            {
                "name": "document",
                "result": "consider",
                "breakdown": {
                    "image_integrity": {"result": "consider"},
                    "data_validation": {"result": "clear"},
                },
            }
        ]
    )
    assert codes == ["document.image_integrity"]
    assert onfido_host_for_region("us-east-1").startswith("https://api.us.")
    assert onfido_host_for_region("ap-south-1").startswith("https://api.eu.")


@pytest.mark.asyncio
async def test_persona_flow_with_respx(respx_mock):
    base = "https://withpersona.com/api/v1"
    respx_mock.post(f"{base}/inquiries").mock(
        return_value=httpx.Response(201, json={"data": {"id": "inq_1"}})
    )
    respx_mock.post(f"{base}/verification/government-ids").mock(
        return_value=httpx.Response(201, json={"data": {"id": "ver_1"}})
    )
    respx_mock.post(f"{base}/verification/government-ids/ver_1/submit").mock(
        return_value=httpx.Response(200, json={})
    )
    respx_mock.post(f"{base}/verification/selfies").mock(
        return_value=httpx.Response(201, json={"data": {"id": "ver_2"}})
    )
    respx_mock.post(f"{base}/verification/selfies/ver_2/submit").mock(
        return_value=httpx.Response(200, json={})
    )
    poll = respx_mock.get(f"{base}/inquiries/inq_1").mock(
        side_effect=[
            httpx.Response(
                200, json={"data": {"id": "inq_1", "attributes": {"status": "pending"}}}
            ),
            httpx.Response(
                200,
                json={
                    "data": {"id": "inq_1", "attributes": {"status": "needs_review"}},
                    "included": [
                        {
                            "type": "verification/government-id",
                            "attributes": {
                                "checks": [
                                    {"name": "id_mrz_detection", "status": "failed"},
                                    {"name": "id_valid", "status": "passed"},
                                ],
                                "selfie-similarity-score": 0.71,
                            },
                        }
                    ],
                },
            ),
        ]
    )
    idv = PersonaIdv("key", template_id="itmpl_x", poll_interval_s=0.0)
    result = await idv.verify(b"id-bytes", b"selfie-bytes", region="eu-central-1")
    assert result.verdict is IdvVerdictKind.NEEDS_REVIEW
    assert result.reason_codes == ["id_mrz_detection"]
    assert result.match_score == 0.71
    assert len(result.payload_hash) == 64 and poll.call_count == 2
    sent = respx_mock.calls[0].request
    assert sent.headers["authorization"] == "Bearer key"


@pytest.mark.asyncio
async def test_onfido_flow_with_respx(respx_mock):
    base = "https://api.eu.onfido.com/v3.6"
    respx_mock.post(f"{base}/applicants").mock(
        return_value=httpx.Response(201, json={"id": "app_1"})
    )
    docs = respx_mock.post(f"{base}/documents").mock(
        return_value=httpx.Response(201, json={"id": "doc_1"})
    )
    respx_mock.post(f"{base}/live_photos").mock(
        return_value=httpx.Response(201, json={"id": "lp_1"})
    )
    respx_mock.post(f"{base}/checks").mock(
        return_value=httpx.Response(201, json={"id": "chk_1", "status": "in_progress"})
    )
    respx_mock.get(f"{base}/checks/chk_1").mock(
        return_value=httpx.Response(
            200, json={"id": "chk_1", "status": "complete", "result": "clear"}
        )
    )
    respx_mock.get(f"{base}/reports", params={"check_id": "chk_1"}).mock(
        return_value=httpx.Response(
            200,
            json={
                "reports": [
                    {
                        "name": "facial_similarity_photo",
                        "result": "clear",
                        "properties": {"score": 0.93},
                    },
                    {"name": "document", "result": "clear"},
                ]
            },
        )
    )
    idv = OnfidoIdv("tok", poll_interval_s=0.0)
    result = await idv.verify(b"id-bytes", b"selfie-bytes", region="eu-central-1")
    assert result.verdict is IdvVerdictKind.PASS
    assert result.reason_codes == [] and result.match_score == 0.93
    assert docs.called and b"id-bytes" in docs.calls[0].request.content
    assert respx_mock.calls[0].request.headers["authorization"] == "Token token=tok"
