"""Agent API batches and state machine, live view, IDV, reports, overrides and publish."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx

from tests.api.conftest import (
    Flow,
    compliance_headers,
    recruiter_headers,
    reviewer_headers,
    service_headers,
)


async def run_live_interview(
    client: httpx.AsyncClient, flow: Flow, *, idv_verdict: str = "pass"
) -> dict[str, Any]:
    """Drive an interview from join to ENDED through the candidate and agent APIs."""
    assert (
        await client.post("/candidate/v1/join", json={"token": flow.join_token})
    ).status_code == 200
    ctx = await client.get(
        f"/agent/v1/interviews/{flow.interview_id}/context", headers=service_headers()
    )
    assert ctx.status_code == 200, ctx.text
    plan = ctx.json()["plan"]
    agent = f"/agent/v1/interviews/{flow.interview_id}"
    for state in ("id_check", "intro"):
        r = await client.post(f"{agent}/state", json={"state": state}, headers=service_headers())
        assert r.status_code == 200, r.text
    idv = await client.post(
        f"{agent}/idv",
        json={
            "attempt": 1,
            "provider": "mock",
            "verdict": idv_verdict,
            "reason_codes": [],
            "match_score": 0.91,
            "id_frame_key": "k/id.jpg",
            "selfie_frame_key": "k/selfie.jpg",
            "payload_hash": "abc",
        },
        headers=service_headers(),
    )
    assert idv.status_code == 201, idv.text
    segments: list[dict[str, Any]] = []
    evaluations: list[dict[str, Any]] = []
    t = 0
    for item in plan["items"]:
        ladder = item["ladders"][0]
        for level in (2, 3):
            agent_seg = {
                "id": str(uuid4()),
                "interview_id": flow.interview_id,
                "speaker": "agent",
                "text": ladder["seed_question"],
                "start_ms": t,
                "end_ms": t + 4000,
            }
            cand_seg = {
                "id": str(uuid4()),
                "interview_id": flow.interview_id,
                "speaker": "candidate",
                "text": f"Answer about {item['topic_name']} at level {level}",
                "start_ms": t + 4000,
                "end_ms": t + 30000,
            }
            segments += [agent_seg, cand_seg]
            evaluations.append(
                {
                    "segment_id": cand_seg["id"],
                    "topic_id": item["topic_id"],
                    "ladder_id": ladder["id"],
                    "level": level,
                    "correctness": 0.8,
                    "depth": 0.7,
                    "specificity": 0.7,
                    "evidence_quote": "...",
                    "action": "climb",
                }
            )
            t += 30000
    r = await client.post(
        f"{agent}/events",
        json={
            "segments": segments[:4],
            "evaluations": evaluations[:2],
            "state": "questioning",
            "checkpoint": {"item_index": 0, "level": 2, "elapsed_ms": 60000},
            "last_agent_text": "Let us begin.",
        },
        headers=service_headers(),
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        f"{agent}/events",
        json={
            "segments": segments[4:],
            "evaluations": evaluations[2:],
            "flags": [
                {
                    "interview_id": flow.interview_id,
                    "kind": "multiple_faces",
                    "start_ms": 100000,
                    "end_ms": 106000,
                    "confidence": 0.7,
                }
            ],
            "checkpoint": {"item_index": 4, "level": 3, "elapsed_ms": t},
        },
        headers=service_headers(),
    )
    assert r.status_code == 200, r.text
    rec = await client.post(
        f"{agent}/recording",
        json={
            "bucket": "recordings-ap-south-1",
            "object_key": f"{flow.interview_id}/room.mp4",
            "duration_ms": t,
            "egress_id": "EG_1",
            "checksum": "sha256:deadbeef",
        },
        headers=service_headers(),
    )
    assert rec.status_code == 201, rec.text
    for state in ("closing", "ended"):
        r = await client.post(f"{agent}/state", json={"state": state}, headers=service_headers())
        assert r.status_code == 200, r.text
    return {"plan": plan, "segments": segments, "last_status": r.json()}


async def test_agent_events_and_state_machine(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    agent = f"/agent/v1/interviews/{flow.interview_id}"
    # Cannot leave SCHEDULED through the agent before the candidate joins.
    r = await client.post(f"{agent}/state", json={"state": "id_check"}, headers=service_headers())
    assert r.status_code == 409 and r.json()["current"] == "scheduled"
    assert (
        await client.post("/candidate/v1/join", json={"token": flow.join_token})
    ).status_code == 200
    # ID check cannot be skipped.
    r = await client.post(f"{agent}/events", json={"state": "intro"}, headers=service_headers())
    assert r.status_code == 409 and r.json() == {
        "detail": "cannot move interview from lobby to intro",
        "current": "lobby",
        "target": "intro",
    }
    r = await client.post(f"{agent}/state", json={"state": "id_check"}, headers=service_headers())
    assert r.status_code == 200 and r.json()["state"] == "id_check"
    r = await client.post(f"{agent}/state", json={"state": "grading"}, headers=service_headers())
    assert r.status_code == 409
    seg_id = str(uuid4())
    batch = {
        "segments": [
            {
                "id": seg_id,
                "interview_id": flow.interview_id,
                "speaker": "agent",
                "text": "Hello",
                "start_ms": 0,
                "end_ms": 1000,
            }
        ],
        "state": "intro",
        "last_agent_text": "Hello",
    }
    r = await client.post(f"{agent}/events", json=batch, headers=service_headers())
    assert (
        r.status_code == 200
        and r.json()["state"] == "intro"
        and r.json()["last_agent_text"] == "Hello"
    )
    # Re-posting the same segment is idempotent.
    r = await client.post(
        f"{agent}/events", json={"segments": batch["segments"]}, headers=service_headers()
    )
    assert r.status_code == 200
    transcript = await client.get(
        f"/api/v1/interviews/{flow.interview_id}/transcript", headers=recruiter_headers()
    )
    assert [s["id"] for s in transcript.json()["segments"]] == [seg_id]


async def test_live_snapshot_and_sse(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    headers = recruiter_headers()
    snap = await client.get(
        f"/api/v1/interviews/{flow.interview_id}/live", params={"snapshot": "true"}, headers=headers
    )
    assert snap.status_code == 200
    assert snap.json()["state"] == "scheduled" and snap.json()["topics_total"] == 0
    assert (
        await client.post("/candidate/v1/join", json={"token": flow.join_token})
    ).status_code == 200
    ctx = await client.get(
        f"/agent/v1/interviews/{flow.interview_id}/context", headers=service_headers()
    )
    plan = ctx.json()["plan"]
    agent = f"/agent/v1/interviews/{flow.interview_id}"
    for state in ("id_check", "intro"):
        await client.post(f"{agent}/state", json={"state": state}, headers=service_headers())
    r = await client.post(
        f"{agent}/events",
        json={
            "state": "questioning",
            "checkpoint": {"item_index": 1, "level": 3, "elapsed_ms": 420000},
            "last_agent_text": "Next topic.",
        },
        headers=service_headers(),
    )
    assert r.status_code == 200
    status = r.json()
    assert status["current_topic"] == plan["items"][1]["topic_name"]
    assert (
        status["current_level"] == 3 and status["topics_done"] == 1 and status["topics_total"] == 5
    )
    assert status["elapsed_ms"] == 420000
    snap = await client.get(
        f"/api/v1/interviews/{flow.interview_id}/live", params={"snapshot": "true"}, headers=headers
    )
    assert (
        snap.json()["state"] == "questioning"
        and snap.json()["current_topic"] == plan["items"][1]["topic_name"]
    )
    sse = await client.get(
        f"/api/v1/interviews/{flow.interview_id}/live", params={"once": "true"}, headers=headers
    )
    assert sse.status_code == 200
    assert sse.headers["content-type"].startswith("text/event-stream")
    assert sse.text.startswith("event: status\ndata: {")
    assert '"state":"questioning"' in sse.text
    denied = await client.get(
        f"/api/v1/interviews/{flow.interview_id}/live",
        params={"snapshot": "true"},
        headers=reviewer_headers(flow.requisition_id),
    )
    assert denied.status_code == 403  # reviewers have no read_live


async def test_full_interview_grading_review_publish(client, flow: Flow, fake_grader) -> None:  # type: ignore[no-untyped-def]
    run = await run_live_interview(client, flow)
    assert run["last_status"]["state"] == "in_review"
    assert len(fake_grader.graded) == 5
    reviewer = reviewer_headers(flow.requisition_id)
    recruiter = recruiter_headers()
    interview = (
        await client.get(f"/api/v1/interviews/{flow.interview_id}", headers=recruiter)
    ).json()
    assert interview["state"] == "in_review" and interview["ended_at"] is not None
    report_id = interview["report_id"]
    assert report_id

    # Recruiters cannot read drafts; assigned reviewers can.
    assert (await client.get(f"/api/v1/reports/{report_id}", headers=recruiter)).status_code == 403
    report = await client.get(f"/api/v1/reports/{report_id}", headers=reviewer)
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["status"] == "draft"  # IDV passed, awaiting human confirmation
    assert body["band_fit"] == "at_band" and body["summary"] == "Fake summary."
    assert len(body["topic_grades"]) == 5
    tg = body["topic_grades"][0]
    assert tg["grade"] == "high_intermediate" and tg["effective_grade"] == "high_intermediate"
    assert tg["evidence"] and tg["evidence"][0]["speaker"] == "candidate"
    assert tg["disagreement"] is False  # live roll-up reached level 3 as well
    assert len(body["line_grades"]) == 10  # 5 live + 5 post
    assert [f["kind"] for f in body["integrity_flags"]] == ["multiple_faces"]
    assert body["idv"]["verdict"] == "pass" and body["idv"]["reviewer_decision"] is None
    assert body["publish_blockers"] == ["idv_not_confirmed"]
    via_interview = await client.get(
        f"/api/v1/interviews/{flow.interview_id}/report", headers=reviewer
    )
    assert via_interview.json()["id"] == report_id

    # Publish is blocked until a human confirms the ID check.
    blocked = await client.post(f"/api/v1/reports/{report_id}/publish", headers=reviewer)
    assert blocked.status_code == 409 and blocked.json()["blockers"] == ["idv_not_confirmed"]

    # IDV: frames need the idv clearance; decision needs assignment or ownership.
    no_idv = recruiter_headers(clearances=["pii"])
    assert (
        await client.get(f"/api/v1/interviews/{flow.interview_id}/idv", headers=no_idv)
    ).status_code == 403
    idv = await client.get(f"/api/v1/interviews/{flow.interview_id}/idv", headers=recruiter)
    assert idv.status_code == 200
    assert idv.json()["id_frame_url"].startswith("memory://idv-vault-ap-south-1/k/id.jpg")
    assert idv.json()["selfie_frame_url"].startswith("memory://idv-vault-ap-south-1/k/selfie.jpg")
    decision = await client.post(
        f"/api/v1/interviews/{flow.interview_id}/idv/decision",
        json={"decision": "confirmed", "note": "matches"},
        headers=recruiter,
    )
    assert decision.status_code == 200, decision.text  # recruiter owns the requisition
    assert decision.json()["reviewer_decision"] == "confirmed"

    # Overrides: reason must be at least 10 characters; effective grade follows the override.
    topic_id = tg["topic_id"]
    short = await client.post(
        f"/api/v1/reports/{report_id}/overrides",
        json={
            "topic_id": topic_id,
            "to_grade": "advanced",
            "reason_category": "too_strict",
            "reason": "short",
        },
        headers=reviewer,
    )
    assert short.status_code == 422
    override = await client.post(
        f"/api/v1/reports/{report_id}/overrides",
        json={
            "topic_id": topic_id,
            "to_grade": "advanced",
            "reason_category": "too_strict",
            "reason": "Candidate described a real multi-region incident.",
        },
        headers=reviewer,
    )
    assert override.status_code == 201, override.text
    graded = {t["topic_id"]: t for t in override.json()["topic_grades"]}
    assert (
        graded[topic_id]["grade"] == "high_intermediate"
        and graded[topic_id]["effective_grade"] == "advanced"
    )
    assert override.json()["overrides"][0]["from_grade"] == "high_intermediate"
    assert override.json()["publish_blockers"] == []
    assert (
        await client.post(
            f"/api/v1/reports/{report_id}/overrides",
            json={
                "topic_id": topic_id,
                "to_grade": "advanced",
                "reason_category": "other",
                "reason": "x" * 20,
            },
            headers=recruiter,
        )
    ).status_code == 403

    # Publish, then everyone in scope can read the published report.
    published = await client.post(f"/api/v1/reports/{report_id}/publish", headers=reviewer)
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "published" and published.json()["published_at"]
    assert (await client.get(f"/api/v1/interviews/{flow.interview_id}", headers=recruiter)).json()[
        "state"
    ] == "published"
    for headers in (recruiter, reviewer, compliance_headers()):
        r = await client.get(f"/api/v1/reports/{report_id}", headers=headers)
        assert r.status_code == 200 and r.json()["status"] == "published"
    assert (
        await client.post(f"/api/v1/reports/{report_id}/publish", headers=reviewer)
    ).status_code == 409
    assert (
        await client.post(
            f"/api/v1/reports/{report_id}/overrides",
            json={
                "topic_id": topic_id,
                "to_grade": "beginner",
                "reason_category": "other",
                "reason": "x" * 20,
            },
            headers=reviewer,
        )
    ).status_code == 409

    # Recording URL (pii clearance) and audit trail.
    url = await client.get(
        f"/api/v1/interviews/{flow.interview_id}/recording-url", headers=recruiter
    )
    assert url.status_code == 200 and url.json()["url"].startswith(
        "memory://recordings-ap-south-1/"
    )
    assert url.json()["expires_in_seconds"] == 300
    audit = await client.get(
        "/api/v1/audit", params={"resource_id": report_id}, headers=compliance_headers()
    )
    actions = {e["action"] for e in audit.json()}
    assert {"report.override", "report.publish", "report.publish.blocked", "report.view"} <= actions


async def test_idv_failure_blocks_report_until_confirmed(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    await run_live_interview(client, flow, idv_verdict="needs_review")
    reviewer = reviewer_headers(flow.requisition_id)
    interview = (
        await client.get(f"/api/v1/interviews/{flow.interview_id}", headers=reviewer)
    ).json()
    report = (
        await client.get(f"/api/v1/reports/{interview['report_id']}", headers=reviewer)
    ).json()
    assert report["status"] == "blocked"
    assert set(report["publish_blockers"]) == {"idv_not_confirmed", "report_status_blocked"}
    rejected = await client.post(
        f"/api/v1/interviews/{flow.interview_id}/idv/decision",
        json={"decision": "rejected"},
        headers=recruiter_headers(),
    )
    assert rejected.status_code == 200
    report = (
        await client.get(f"/api/v1/reports/{interview['report_id']}", headers=reviewer)
    ).json()
    assert report["status"] == "blocked" and "idv_not_confirmed" in report["publish_blockers"]
    confirmed = await client.post(
        f"/api/v1/interviews/{flow.interview_id}/idv/decision",
        json={"decision": "confirmed"},
        headers=recruiter_headers(),
    )
    assert confirmed.status_code == 200
    report = (
        await client.get(f"/api/v1/reports/{interview['report_id']}", headers=reviewer)
    ).json()
    assert report["status"] == "draft" and report["publish_blockers"] == []
    history = await client.get(
        f"/api/v1/interviews/{flow.interview_id}/idv/history", headers=recruiter_headers()
    )
    assert history.status_code == 200 and len(history.json()) == 1
