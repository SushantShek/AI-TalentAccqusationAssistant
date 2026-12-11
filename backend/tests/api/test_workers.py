"""Worker tasks through the in-process runner, with the engine replaced by fakes."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from interview_agent.core.models import InterviewState, Speaker, TranscriptSegment, TurnEvaluation
from interview_agent.db.models import InterviewRow, ReportRow
from interview_agent.db.repositories.base import RegionScope
from interview_agent.db.repositories.grading import GradingRepository
from interview_agent.db.repositories.interviews import InterviewRepository
from interview_agent.providers.workflow.inprocess import (
    TASK_REGISTRY,
    InProcessWorkflowRunner,
    run_task,
)
from interview_agent.workers import tasks
from tests.api.conftest import Flow


def test_all_design_tasks_registered() -> None:
    assert set(TASK_REGISTRY) >= {
        "plan.generate",
        "resume.parse",
        "topic_sheet.parse",
        "grading.topic",
        "grading.synthesise",
        "integrity.summarise",
        "idv.finalise",
        "recording.finalise",
        "retention.sweep",
    }
    assert set(tasks.CELERY_TASKS) == set(TASK_REGISTRY)
    assert tasks.CELERY_TASKS["grading.topic"].acks_late is True


def test_celery_payload_bridge() -> None:
    assert tasks._payload_from_args(({"a": 1},)) == {"a": 1}
    assert tasks._payload_from_args(([{"r": 1}], {"interview_id": "x"})) == {
        "interview_id": "x",
        "results": [{"r": 1}],
    }
    with pytest.raises(TypeError):
        tasks._payload_from_args((1, 2, 3))


async def test_plan_generate_in_process(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    runner = InProcessWorkflowRunner()
    run_id = await runner.submit(
        "plan.generate",
        {"interview_id": flow.interview_id},
        idempotency_key=f"plan:{flow.interview_id}",
    )
    status = await runner.status(run_id)
    assert status.state == "succeeded", status.error
    assert status.result and status.result["version"] == 1 and status.result["items"] == 5
    # Same idempotency key: the runner returns the recorded result without re-running.
    again = await runner.submit(
        "plan.generate",
        {"interview_id": flow.interview_id},
        idempotency_key=f"plan:{flow.interview_id}",
    )
    assert again == run_id
    missing = await runner.submit("plan.generate", {"interview_id": str(uuid4())})
    assert (await runner.status(missing)).state == "failed"


async def test_fan_out_and_join_write_report(client, flow: Flow, db, fake_grader) -> None:  # type: ignore[no-untyped-def]
    await run_task("plan.generate", {"interview_id": flow.interview_id})
    interview_id = UUID(flow.interview_id)
    async with db() as session, session.begin():
        repo = InterviewRepository(session, RegionScope.unrestricted())
        interview = await repo.get(interview_id)
        assert interview is not None
        plan = await repo.latest_plan(interview_id)
        assert plan is not None
        for state in (
            InterviewState.LOBBY,
            InterviewState.ID_CHECK,
            InterviewState.INTRO,
            InterviewState.QUESTIONING,
            InterviewState.CLOSING,
            InterviewState.ENDED,
            InterviewState.GRADING,
        ):
            await repo.transition(interview, state)
        seg = TranscriptSegment(
            interview_id=interview_id,
            speaker=Speaker.CANDIDATE,
            text="answer",
            start_ms=0,
            end_ms=5000,
        )
        await repo.add_segments(interview, [seg])
        item = plan.items[0]
        await repo.add_evaluations(
            interview,
            [
                TurnEvaluation(
                    interview_id=interview_id,
                    segment_id=seg.id,
                    topic_id=UUID(item["topic_id"]),
                    ladder_id=UUID(item["ladders"][0]["id"]),
                    level=1,
                    correctness=0.9,
                    depth=0.8,
                    specificity=0.8,
                    action="climb",
                )
            ],
        )
        items = list(plan.items)
    from interview_agent.api.postflow import topic_payloads

    runner = InProcessWorkflowRunner()
    run_id = await runner.fan_out(
        "grading.topic",
        topic_payloads(interview, items),
        join_task="grading.synthesise",
        join_payload={"interview_id": flow.interview_id},
        idempotency_key=f"grading:{flow.interview_id}",
    )
    status = await runner.status(run_id)
    assert status.state == "succeeded", status.error
    assert (
        status.result
        and status.result["topics"] == 5
        and status.result["interview_state"] == "in_review"
    )
    # Only the topic the candidate actually answered on reaches the grader; the other four
    # are stored as "not enough evidence" without a model call.
    assert len(fake_grader.graded) == 1
    async with db() as session:
        report = await GradingRepository(session).latest_report(interview_id)
        assert isinstance(report, ReportRow)
        assert report.status == "blocked"  # no IDV check at all
        assert report.model_json["topics_graded"] == 5
        merged = report.model_json["merged_topic_grades"]
        assert len(merged) == 5
        # Live roll-up reached level 1 on topic 0 vs level 3 post: the merge flags disagreement.
        by_topic = {m["topic_id"]: m for m in merged}
        assert by_topic[items[0]["topic_id"]]["disagreement"] is True
        assert by_topic[items[0]["topic_id"]]["confidence"] == "low"
        assert by_topic[items[1]["topic_id"]]["disagreement"] is False
        assert by_topic[items[1]["topic_id"]]["grade"] == "not_enough_evidence"
        live = await GradingRepository(session).list_topic_grades(interview_id, source="live")
        assert len(live) == 1 and live[0].level == 1 and live[0].grade == "beginner"
        row = await session.get(InterviewRow, interview_id)
        assert row is not None and row.state == "in_review"
    summary = await run_task("integrity.summarise", {"interview_id": flow.interview_id})
    assert summary["summary"] == {} and summary["report_updated"] is True
    idv = await run_task("idv.finalise", {"interview_id": flow.interview_id})
    assert idv["verdict"] is None and idv["blocks_report"] is True


async def test_recording_finalise_and_stubs(client, flow: Flow, db) -> None:  # type: ignore[no-untyped-def]
    interview_id = UUID(flow.interview_id)
    assert (await run_task("recording.finalise", {"interview_id": flow.interview_id})) == {
        "interview_id": flow.interview_id,
        "ok": False,
        "reason": "no_recording",
    }
    from interview_agent.core.models import Recording

    async with db() as session, session.begin():
        repo = InterviewRepository(session)
        interview = await repo.get(interview_id)
        assert interview is not None
        await repo.upsert_recording(
            interview,
            Recording(interview_id=interview_id, bucket="b", object_key="k", checksum=None),
        )
    result = await run_task("recording.finalise", {"interview_id": flow.interview_id})
    assert result["ok"] is False and result["reason"] == "missing_checksum"
    async with db() as session, session.begin():
        repo = InterviewRepository(session)
        interview = await repo.get(interview_id)
        assert interview is not None
        await repo.upsert_recording(
            interview,
            Recording(interview_id=interview_id, bucket="b", object_key="k", checksum="abc"),
        )
    result = await run_task("recording.finalise", {"interview_id": flow.interview_id})
    assert result["ok"] is True and result["checksum"] == "abc"
    assert await run_task("retention.sweep", {"region": "ap-south-1"}) == {
        "region": "ap-south-1",
        "swept": 0,
    }


async def test_topic_sheet_parse_is_idempotent(client, flow: Flow) -> None:  # type: ignore[no-untyped-def]
    from interview_agent.providers.registry import default_object_store

    store = default_object_store()
    key = f"topic-sheets/{flow.requisition_id}/rerun/sheet.csv"
    await store.put(
        "uploads",
        key,
        b"topic,subtopics,weight,must_cover,target_depth,band_notes\nKafka,streams,3,true,3,\n",
        content_type="text/csv",
    )
    sheet_id = str(uuid4())
    payload = {
        "requisition_id": flow.requisition_id,
        "sheet_id": sheet_id,
        "bucket": "uploads",
        "file_key": key,
        "filename": "sheet.csv",
    }
    first = await run_task("topic_sheet.parse", payload)
    second = await run_task("topic_sheet.parse", payload)
    assert first == second == {"topic_sheet_id": sheet_id, "version": 2, "topics": 1}


def test_live_rollup_rules() -> None:
    from types import SimpleNamespace

    interview_id, topic, ladder_a, ladder_b = uuid4(), uuid4(), uuid4(), uuid4()
    plan = [
        {
            "topic_id": str(topic),
            "topic_name": "T",
            "ladders": [{"id": str(ladder_a), "title": "A"}, {"id": str(ladder_b), "title": "B"}],
        }
    ]

    def ev(ladder: UUID, level: int, composite: float) -> SimpleNamespace:
        return SimpleNamespace(
            topic_id=topic, ladder_id=ladder, level=level, composite=composite, segment_id=uuid4()
        )

    lines, topics = tasks.derive_live_grades(
        interview_id,
        [ev(ladder_a, 2, 0.9), ev(ladder_a, 3, 0.7), ev(ladder_a, 4, 0.3), ev(ladder_b, 1, 0.8)],
        plan,
    )  # type: ignore[arg-type]
    assert {lg.ladder_title: lg.deepest_level for lg in lines} == {"A": 3, "B": 1}
    assert topics[0].level == 2  # lines disagree by two levels: lowered one step
    assert topics[0].grade == "intermediate" and topics[0].confidence == "low"


def test_celery_runner_maps_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    from types import SimpleNamespace

    import celery

    from interview_agent.providers.workflow.celery_runner import CeleryWorkflowRunner

    calls: list[tuple[object, ...]] = []

    class Sig:
        def __init__(self, name: str, args: list[object]) -> None:
            self.name, self.args = name, args

        def apply_async(self, task_id: str | None = None) -> SimpleNamespace:
            calls.append(("apply_async", self.name, self.args, task_id))
            return SimpleNamespace(id=task_id or "generated-id")

    class App:
        def signature(self, name: str, args: list[object]) -> Sig:
            return Sig(name, args)

    class FakeChord:
        def __init__(self, header: list[Sig]) -> None:
            self.header = header

        def __call__(self, body: Sig, task_id: str | None = None) -> SimpleNamespace:
            calls.append(("chord", [s.name for s in self.header], body.name, body.args, task_id))
            return SimpleNamespace(id=task_id)

    monkeypatch.setattr(celery, "chord", FakeChord)
    runner = CeleryWorkflowRunner(App())
    run_id = asyncio.run(runner.submit("plan.generate", {"interview_id": "x"}, idempotency_key="k"))
    assert run_id == "k"
    assert calls[-1] == ("apply_async", "plan.generate", [{"interview_id": "x"}], "k")
    rid = asyncio.run(
        runner.fan_out(
            "grading.topic",
            [{"t": 1}, {"t": 2}],
            join_task="grading.synthesise",
            join_payload={"interview_id": "x"},
            idempotency_key="g",
        )
    )
    assert rid == "g"
    assert calls[-1] == (
        "chord",
        ["grading.topic", "grading.topic"],
        "grading.synthesise",
        [{"interview_id": "x"}],
        "g",
    )
    # Empty header: the join runs directly with an empty results list.
    asyncio.run(
        runner.fan_out(
            "grading.topic",
            [],
            join_task="grading.synthesise",
            join_payload={"interview_id": "y"},
            idempotency_key="e",
        )
    )
    assert calls[-1] == ("apply_async", "grading.synthesise", [[], {"interview_id": "y"}], "e")

    states = iter(
        [
            ("SUCCESS", {"ok": True}),
            ("FAILURE", RuntimeError("boom")),
            ("STARTED", None),
            ("PENDING", None),
        ]
    )

    class FakeAsyncResult:
        def __init__(self, run_id: str, app: object) -> None:
            self.state, self.result = next(states)

    monkeypatch.setattr("celery.result.AsyncResult", FakeAsyncResult)
    assert asyncio.run(runner.status("1")).model_dump() == {
        "run_id": "1",
        "state": "succeeded",
        "result": {"ok": True},
        "error": None,
    }
    failed = asyncio.run(runner.status("2"))
    assert failed.state == "failed" and failed.error == "boom"
    assert asyncio.run(runner.status("3")).state == "running"
    assert asyncio.run(runner.status("4")).state == "pending"
