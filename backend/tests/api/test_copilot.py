"""Copilot format over HTTP: scheduling curates the list, the interviewer runs it, grading
follows."""

from __future__ import annotations

import io
import math
import struct
import wave

from tests.api.conftest import Flow, dev_headers, recruiter_headers, reviewer_headers


def interviewer_headers(requisition_id: str) -> dict[str, str]:
    return dev_headers(
        id="dev-interviewer",
        email="interviewer@example.com",
        roles=["interviewer"],
        regions=["ap-south-1"],
        business_units=["Digital"],
        clearances=[],
        assigned_requisitions=[requisition_id],
    )


def _wav(seconds: float = 0.5, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        frames = b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
            for i in range(int(seconds * rate))
        )
        wf.writeframes(frames)
    return buf.getvalue()


async def _schedule_copilot(client, flow: Flow) -> dict:  # type: ignore[no-untyped-def]
    r = await client.post(
        "/api/v1/interviews",
        json={
            "requisition_id": flow.requisition_id,
            "candidate_id": flow.candidate["id"],
            "scheduled_at": "2030-02-01T10:00:00Z",
            "interview_mode": "copilot",
        },
        headers=recruiter_headers(),
    )
    assert r.status_code == 201, r.text
    return r.json()


async def test_copilot_interview_is_curated_on_scheduling_and_run_by_the_interviewer(
    client, flow: Flow
) -> None:  # type: ignore[no-untyped-def]
    interview = await _schedule_copilot(client, flow)
    assert interview["interview_mode"] == "copilot"
    iid = interview["id"]
    me = interviewer_headers(flow.requisition_id)

    # The in-process runner curated the list while scheduling.
    r = await client.get(f"/api/v1/interviews/{iid}/copilot", headers=me)
    assert r.status_code == 200, r.text
    state = r.json()
    assert state["ready"] and state["topics"], state
    assert all(t["questions"] for t in state["topics"])
    assert state["current"] is None and state["state"] == "scheduled"
    guide = state["topics"][0]["questions"][0]
    assert "question" in guide and "answer_guide" in guide and "references" in guide

    # Not before start.
    r = await client.post(
        f"/api/v1/interviews/{iid}/copilot/next", json={"choice": "new_topic"}, headers=me
    )
    assert r.status_code == 409

    r = await client.post(f"/api/v1/interviews/{iid}/copilot/start", headers=me)
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "questioning"

    r = await client.post(
        f"/api/v1/interviews/{iid}/copilot/next", json={"choice": "new_topic"}, headers=me
    )
    assert r.status_code == 200, r.text
    state = r.json()
    first = state["current"]
    assert first and first["kind"] == "seed" and state["awaiting_answer"]

    r = await client.post(
        f"/api/v1/interviews/{iid}/copilot/answer",
        json={
            "text": "We keyed the consumer on the payment intent id and stored it with a "
            "unique constraint.",
            "source": "typed",
        },
        headers=me,
    )
    assert r.status_code == 200, r.text
    state = r.json()
    assert state["history"][-1]["answer"] and state["history"][-1]["composite"] is not None
    assert not state["awaiting_answer"]

    r = await client.post(
        f"/api/v1/interviews/{iid}/copilot/next", json={"choice": "follow_up"}, headers=me
    )
    assert r.status_code == 200, r.text
    follow = r.json()["current"]
    assert follow["kind"] == "follow_up" and follow["topic_id"] == first["topic_id"]
    assert follow["question"].strip().endswith("?")

    r = await client.post(
        f"/api/v1/interviews/{iid}/copilot/answer",
        json={"text": "Then we added a reconciliation job."},
        headers=me,
    )
    assert r.status_code == 200, r.text

    other_topic = next(t for t in r.json()["topics"] if t["topic_id"] != first["topic_id"])
    r = await client.post(
        f"/api/v1/interviews/{iid}/copilot/next",
        json={"choice": "new_topic", "topic_id": other_topic["topic_id"]},
        headers=me,
    )
    assert r.status_code == 200 and r.json()["current"]["topic_id"] == other_topic["topic_id"]

    # Transcription accepts a PCM16 WAV clip and answers with the configured provider.
    r = await client.post(
        f"/api/v1/interviews/{iid}/copilot/transcribe",
        files={"audio": ("clip.wav", _wav(), "audio/wav")},
        headers=me,
    )
    assert r.status_code == 200, r.text
    assert r.json()["provider"] == "mock" and r.json()["duration_ms"] >= 400
    r = await client.post(
        f"/api/v1/interviews/{iid}/copilot/transcribe",
        files={"audio": ("clip.wav", b"not a wav", "audio/wav")},
        headers=me,
    )
    assert r.status_code == 422

    # The transcript holds the questions as the agent's turns and the answers as the candidate's.
    r = await client.get(f"/api/v1/interviews/{iid}/transcript", headers=recruiter_headers())
    speakers = [s["speaker"] for s in r.json()["segments"]]
    assert speakers.count("agent") == 2 and speakers.count("candidate") == 2

    # End: the same post-interview fan-out grades it (in-process runner: synchronously).
    r = await client.post(f"/api/v1/interviews/{iid}/copilot/end", headers=me)
    assert r.status_code == 200, r.text
    r = await client.get(f"/api/v1/interviews/{iid}", headers=recruiter_headers())
    assert r.json()["state"] in ("in_review", "grading"), r.json()["state"]
    r = await client.get(
        f"/api/v1/interviews/{iid}/report", headers=reviewer_headers(flow.requisition_id)
    )
    assert r.status_code == 200, r.text
    graded = [t for t in r.json()["topic_grades"] if t["topic_id"] == first["topic_id"]]
    assert graded and graded[0]["grade"] != "not_enough_evidence", graded
    # The interviewer reads the draft but cannot publish.
    r = await client.get(f"/api/v1/interviews/{iid}/report", headers=me)
    assert r.status_code == 200
    r = await client.post(f"/api/v1/reports/{r.json()['id']}/publish", headers=me)
    assert r.status_code == 403


async def test_copilot_routes_are_for_the_copilot_format_and_assigned_interviewers_only(
    client, flow: Flow
) -> None:  # type: ignore[no-untyped-def]
    # The default-format interview from the fixture is not a copilot interview.
    r = await client.get(
        f"/api/v1/interviews/{flow.interview_id}/copilot", headers=recruiter_headers()
    )
    assert r.status_code == 409
    interview = await _schedule_copilot(client, flow)
    iid = interview["id"]
    unassigned = interviewer_headers("00000000-0000-0000-0000-000000000000")
    r = await client.post(f"/api/v1/interviews/{iid}/copilot/start", headers=unassigned)
    assert r.status_code in (403, 404)
    r = await client.post(
        f"/api/v1/interviews/{iid}/copilot/start", headers=reviewer_headers(flow.requisition_id)
    )
    assert r.status_code == 403, "reviewers grade; they do not run the interview"
    r = await client.post(f"/api/v1/interviews/{iid}/copilot/start", headers=recruiter_headers())
    assert r.status_code == 200, "the recruiter may run it too"
