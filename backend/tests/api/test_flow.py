"""Recruiter flow: requisition, topic sheet, candidate, resume, interview, join, plan."""

from __future__ import annotations

import json

import jwt

from tests.api.conftest import TOPIC_SHEET_CSV, Flow, recruiter_headers, reviewer_headers


async def test_topic_sheet_csv_parsed(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    sheet = flow.sheet
    assert sheet["version"] == 1
    assert sheet["source_format"] == "csv"
    assert sheet["source_file_key"].startswith(f"topic-sheets/{flow.requisition_id}/")
    names = [t["name"] for t in sheet["topics"]]
    assert names == [
        "Distributed systems",
        "Java and JVM",
        "Cloud architecture (AWS)",
        "Testing strategy",
        "System design",
    ]
    first = sheet["topics"][0]
    assert first["subtopics"] == ["consistency", "partitioning", "idempotency"]
    assert first["weight"] == 5 and first["must_cover"] is True and first["target_depth"] == 4
    assert sheet["topics"][2]["must_cover"] is False and sheet["topics"][2]["band_notes"] is None
    req = await client.get(
        f"/api/v1/requisitions/{flow.requisition_id}", headers=recruiter_headers()
    )
    assert req.json()["active_topic_sheet_id"] == sheet["id"]
    assert req.json()["interview_count"] == 1


async def test_topic_sheet_manual_json_versions(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    r = await client.post(
        f"/api/v1/requisitions/{flow.requisition_id}/topic-sheets",
        json={"topics": [{"name": "Observability", "subtopics": ["tracing"], "weight": 2}]},
        headers=recruiter_headers(),
    )
    assert r.status_code == 201, r.text
    assert r.json()["version"] == 2 and r.json()["source_format"] == "manual"
    listing = await client.get(
        f"/api/v1/requisitions/{flow.requisition_id}/topic-sheets", headers=recruiter_headers()
    )
    assert [s["version"] for s in listing.json()] == [2, 1]
    empty = await client.post(
        f"/api/v1/requisitions/{flow.requisition_id}/topic-sheets",
        json={"topics": []},
        headers=recruiter_headers(),
    )
    assert empty.status_code == 422
    bad_csv = await client.post(
        f"/api/v1/requisitions/{flow.requisition_id}/topic-sheets",
        files={"file": ("sheet.csv", b"topic,weight\n", "text/csv")},
        headers=recruiter_headers(),
    )
    assert bad_csv.status_code == 422


async def test_resume_upload_builds_profile(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    profile = flow.profile
    assert profile["candidate_id"] == flow.candidate["id"]
    assert profile["stated_years"] == 9.0
    assert any("Kafka" in c["text"] for c in profile["claims"])
    cand = await client.get(
        f"/api/v1/candidates/{flow.candidate['id']}", headers=recruiter_headers()
    )
    assert cand.json()["resume_parsed"] is True
    assert cand.json()["stated_years"] == 9.0
    assert cand.json()["resume_file_key"].startswith(f"resumes/{flow.candidate['id']}/")
    again = await client.get(
        f"/api/v1/candidates/{flow.candidate['id']}/resume", headers=recruiter_headers()
    )
    assert again.status_code == 200 and again.json()["summary"].startswith("Fake summary")


async def test_candidate_multipart_create_with_resume(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    r = await client.post(
        "/api/v1/candidates",
        data={"region": "ap-south-1", "full_name": "Ravi Kumar", "email": "ravi@example.com"},
        files={"resume": ("cv.txt", b"Built things for 4 years", "text/plain")},
        headers=recruiter_headers(),
    )
    assert r.status_code == 201, r.text
    assert r.json()["resume_parsed"] is True and r.json()["stated_years"] == 4.0


async def test_interview_create_returns_join_link(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    interview = flow.interview
    assert interview["state"] == "scheduled"
    assert interview["room_name"] == f"interview-{interview['id']}"
    assert interview["join_url"].startswith("http://candidate.test/join/")
    assert (
        interview["candidate_name"] == "Asha Rao" and interview["requisition_title"] == "Tech Lead"
    )
    assert interview["band"] == "tech_lead" and interview["region"] == "ap-south-1"
    # Follow-up reads never include the join link.
    again = await client.get(f"/api/v1/interviews/{flow.interview_id}", headers=recruiter_headers())
    assert again.json()["join_url"] is None
    reissued = await client.post(
        f"/api/v1/interviews/{flow.interview_id}/join-link", headers=recruiter_headers()
    )
    assert reissued.status_code == 200 and reissued.json()["join_url"] != interview["join_url"]
    # The previous link is revoked.
    old = await client.post("/candidate/v1/join", json={"token": flow.join_token})
    assert old.status_code == 401


async def test_interview_create_requires_sheet_and_same_region(client) -> None:  # type: ignore[no-untyped-def]
    headers = recruiter_headers(region="global", business_unit="all")
    req = (
        await client.post(
            "/api/v1/requisitions",
            json={
                "title": "SE",
                "band": "software_engineer",
                "business_unit": "Digital",
                "region": "ap-south-1",
            },
            headers=headers,
        )
    ).json()
    cand = (
        await client.post(
            "/api/v1/candidates",
            json={"region": "eu-central-1", "full_name": "Eve Example", "email": "eve@example.com"},
            headers=headers,
        )
    ).json()
    r = await client.post(
        "/api/v1/interviews",
        json={
            "requisition_id": req["id"],
            "candidate_id": cand["id"],
            "scheduled_at": "2030-01-01T10:00:00Z",
        },
        headers=headers,
    )
    assert r.status_code == 409 and "same region" in r.json()["detail"]
    cand2 = (
        await client.post(
            "/api/v1/candidates",
            json={"region": "ap-south-1", "full_name": "Ann Example", "email": "ann@example.com"},
            headers=headers,
        )
    ).json()
    r = await client.post(
        "/api/v1/interviews",
        json={
            "requisition_id": req["id"],
            "candidate_id": cand2["id"],
            "scheduled_at": "2030-01-01T10:00:00Z",
        },
        headers=headers,
    )
    assert r.status_code == 409 and "topic sheet" in r.json()["detail"]


async def test_plan_generate_get_patch(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    headers = recruiter_headers()
    missing = await client.get(f"/api/v1/interviews/{flow.interview_id}/plan", headers=headers)
    assert missing.status_code == 404
    r = await client.post(f"/api/v1/interviews/{flow.interview_id}/plan", headers=headers)
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["version"] == 1 and len(plan["items"]) == 5
    assert plan["band"] == "tech_lead" and plan["minutes_total"] == 50.0
    assert plan["band_mismatch_note"] is None  # 9 years fits Tech Lead (7-11)
    topic_ids = [i["topic_id"] for i in plan["items"]]
    r = await client.patch(
        f"/api/v1/interviews/{flow.interview_id}/plan",
        json={"pin_topic_ids": [topic_ids[0]], "exclude_topic_ids": [topic_ids[2]]},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    patched = r.json()
    assert patched["version"] == 2 and patched["generated_by"] == "recruiter"
    by_id = {i["topic_id"]: i for i in patched["items"]}
    assert by_id[topic_ids[0]]["pinned"] is True
    assert by_id[topic_ids[2]]["excluded"] is True
    unknown = await client.patch(
        f"/api/v1/interviews/{flow.interview_id}/plan",
        json={"pin_topic_ids": [str(flow.interview["id"])]},
        headers=headers,
    )
    assert unknown.status_code == 422
    # Assigned reviewers may read the plan but not edit it.
    reviewer = reviewer_headers(flow.requisition_id)
    assert (
        await client.get(f"/api/v1/interviews/{flow.interview_id}/plan", headers=reviewer)
    ).status_code == 200
    assert (
        await client.patch(
            f"/api/v1/interviews/{flow.interview_id}/plan", json={}, headers=reviewer
        )
    ).status_code == 403


async def test_band_mismatch_note(client) -> None:  # type: ignore[no-untyped-def]
    headers = recruiter_headers()
    req = (
        await client.post(
            "/api/v1/requisitions",
            json={
                "title": "Architect",
                "band": "architect",
                "business_unit": "Digital",
                "region": "ap-south-1",
            },
            headers=headers,
        )
    ).json()
    assert (
        await client.post(
            f"/api/v1/requisitions/{req['id']}/topic-sheets",
            files={"file": ("s.csv", TOPIC_SHEET_CSV.encode(), "text/csv")},
            headers=headers,
        )
    ).status_code == 201
    cand = (
        await client.post(
            "/api/v1/candidates",
            json={
                "region": "ap-south-1",
                "full_name": "Junior Dev",
                "email": "jr@example.com",
                "stated_years": 2,
            },
            headers=headers,
        )
    ).json()
    interview = (
        await client.post(
            "/api/v1/interviews",
            json={
                "requisition_id": req["id"],
                "candidate_id": cand["id"],
                "scheduled_at": "2030-01-01T10:00:00Z",
            },
            headers=headers,
        )
    ).json()
    plan = (await client.post(f"/api/v1/interviews/{interview['id']}/plan", headers=headers)).json()
    assert plan["band_mismatch_note"] and "Software Engineer" in plan["band_mismatch_note"]


async def test_candidate_join_and_livekit_token(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    r = await client.post("/candidate/v1/join", json={"token": flow.join_token})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["interview_id"] == flow.interview_id
    assert body["room_name"] == f"interview-{flow.interview_id}"
    assert body["candidate_first_name"] == "Asha"
    assert body["state"] == "lobby" and body["minutes_total"] == 50.0
    assert "recorded" in body["recording_notice"]
    claims = jwt.decode(body["livekit_token"], "devsecret", algorithms=["HS256"])
    assert claims["iss"] == "devkey"
    assert claims["sub"] == f"candidate-{flow.interview_id}"
    assert claims["video"]["room"] == f"interview-{flow.interview_id}"
    assert claims["video"]["roomJoin"] is True and claims["video"]["canPublishData"] is True
    interview = await client.get(
        f"/api/v1/interviews/{flow.interview_id}", headers=recruiter_headers()
    )
    assert interview.json()["state"] == "lobby" and interview.json()["started_at"] is not None
    # Rejoin while live mints another token without touching the state.
    rejoin = await client.post("/candidate/v1/rejoin", json={"token": flow.join_token})
    assert rejoin.status_code == 200 and rejoin.json()["state"] == "lobby"


async def test_candidate_consent_and_events(client, flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    assert (
        await client.post("/candidate/v1/join", json={"token": flow.join_token})
    ).status_code == 200
    headers = {"Authorization": f"Bearer {flow.join_token}"}
    r = await client.post(
        "/candidate/v1/consent", json={"recording": True, "id_capture": True}, headers=headers
    )
    assert r.status_code == 200
    r = await client.post(
        "/candidate/v1/events",
        json={"kind": "focus_lost", "at_ms": 1000, "details": {"duration_ms": 4000}},
        headers=headers,
    )
    assert r.status_code == 200 and r.json()["flags_created"] == 1
    r = await client.post(
        "/candidate/v1/events", json={"kind": "visibility_hidden", "at_ms": 9000}, headers=headers
    )
    assert r.json()["flags_created"] == 0
    r = await client.post(
        f"/candidate/v1/interviews/{flow.interview_id}/events",
        json={"kind": "visibility_visible", "at_ms": 12000},
        headers=headers,
    )
    assert r.json()["flags_created"] == 1  # paired with the hidden event
    r = await client.post(
        "/candidate/v1/events",
        json={"kind": "device_change", "at_ms": 13000, "details": {"camera": False}},
        headers=headers,
    )
    assert r.json()["flags_created"] == 0
    other = await client.post(
        f"/candidate/v1/interviews/{flow.requisition_id}/events",
        json={"kind": "focus_lost", "at_ms": 1},
        headers=headers,
    )
    assert other.status_code == 403
    live = await client.get(
        f"/api/v1/interviews/{flow.interview_id}/live",
        params={"snapshot": "true"},
        headers=recruiter_headers(),
    )
    assert live.status_code == 200
    flags = live.json()["flags"]
    assert [f["kind"] for f in flags] == ["focus_lost", "focus_lost"]
    assert flags[0]["start_ms"] == 1000 and flags[0]["end_ms"] == 5000
    assert flags[1]["start_ms"] == 9000 and flags[1]["end_ms"] == 12000
    from sqlalchemy import select

    from interview_agent.db.models import CandidateEventRow, InterviewRow

    async with db() as session:
        interview = await session.get(InterviewRow, flow.interview["id"])
        assert interview.consent_recording and interview.consent_id_capture and interview.consent_at
        events = (
            (await session.execute(select(CandidateEventRow).order_by(CandidateEventRow.at_ms)))
            .scalars()
            .all()
        )
        assert [e.kind for e in events] == [
            "focus_lost",
            "visibility_hidden",
            "visibility_visible",
            "device_change",
        ]


async def test_me_and_health(client) -> None:  # type: ignore[no-untyped-def]
    assert (await client.get("/healthz")).json() == {"status": "ok"}
    ready = await client.get("/readyz")
    assert ready.status_code == 200 and ready.json()["checks"]["database"] == "ok"
    me = await client.get("/api/v1/me", headers=recruiter_headers())
    assert me.json()["email"] == "recruiter@interview.local"
    assert "x-request-id" in me.headers


async def test_abort_from_scheduled_writes_incomplete_report(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    headers = recruiter_headers()
    r = await client.post(f"/api/v1/interviews/{flow.interview_id}/abort", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "in_review"  # aborted -> grading -> in_review (partial grading)
    assert r.json()["report_id"]
    report = await client.get(
        f"/api/v1/reports/{r.json()['report_id']}", headers=reviewer_headers(flow.requisition_id)
    )
    assert report.status_code == 200
    assert report.json()["status"] == "incomplete"
    assert "report_status_incomplete" in report.json()["publish_blockers"]
    again = await client.post(f"/api/v1/interviews/{flow.interview_id}/abort", headers=headers)
    assert again.status_code == 409
    assert json.loads(again.text)["current"] == "in_review"


async def test_interview_mode_is_chosen_per_interview_and_read_by_the_agent(
    client, flow: Flow
) -> None:  # type: ignore[no-untyped-def]
    """Both interviewers coexist: the recruiter picks the format when scheduling, the row keeps
    it, and the agent asks the API which flow to run instead of reading its own environment."""
    from tests.api.conftest import service_headers

    default_mode = flow.interview["interview_mode"]
    assert default_mode in ("question_bank", "plan"), "omitted = deployment default, stored"

    other = "plan" if default_mode == "question_bank" else "question_bank"
    r = await client.post(
        "/api/v1/interviews",
        json={
            "requisition_id": flow.requisition_id,
            "candidate_id": flow.candidate["id"],
            "scheduled_at": "2030-01-02T10:00:00Z",
            "interview_mode": other,
        },
        headers=recruiter_headers(),
    )
    assert r.status_code == 201, r.text
    chosen = r.json()
    assert chosen["interview_mode"] == other
    again = await client.get(f"/api/v1/interviews/{chosen['id']}", headers=recruiter_headers())
    assert again.json()["interview_mode"] == other

    r = await client.get(f"/agent/v1/interviews/{chosen['id']}/mode", headers=service_headers())
    assert r.status_code == 200 and r.json()["interview_mode"] == other
    assert r.json()["source"] == "interview"
    r = await client.get(
        f"/agent/v1/interviews/{flow.interview_id}/mode", headers=service_headers()
    )
    assert r.status_code == 200 and r.json()["interview_mode"] == default_mode

    # Both agent contexts carry the mode, whichever flow the agent is in.
    r = await client.get(
        f"/agent/v1/interviews/{chosen['id']}/qa-context", headers=service_headers()
    )
    assert r.status_code == 200 and r.json()["interview_mode"] == other

    r = await client.post(
        "/api/v1/interviews",
        json={
            "requisition_id": flow.requisition_id,
            "candidate_id": flow.candidate["id"],
            "scheduled_at": "2030-01-03T10:00:00Z",
            "interview_mode": "freestyle",
        },
        headers=recruiter_headers(),
    )
    assert r.status_code == 422, "unknown modes are rejected at the API"
