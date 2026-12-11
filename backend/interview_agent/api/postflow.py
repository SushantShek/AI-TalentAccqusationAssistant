"""Post-interview fan-out: started when an interview reaches ENDED (or is aborted)."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from interview_agent.core.models import InterviewState
from interview_agent.db.models import InterviewRow
from interview_agent.db.repositories.base import RegionScope
from interview_agent.db.repositories.interviews import InterviewRepository
from interview_agent.providers.base import WorkflowRunner

log = logging.getLogger(__name__)


def topic_payloads(
    interview: InterviewRow, plan_items: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for item in sorted(plan_items, key=lambda i: int(i.get("order", 0))):
        if item.get("excluded"):
            continue
        ladders = [
            {
                "id": str(ladder.get("id", "")),
                "title": str(ladder.get("title", "")),
                "seed_question": str(ladder.get("seed_question", "")),
            }
            for ladder in item.get("ladders", [])
        ]
        payloads.append(
            {
                "interview_id": str(interview.id),
                "topic_id": str(item["topic_id"]),
                "topic_name": str(item.get("topic_name", "")),
                "band": interview.band,
                "ladders": ladders,
            }
        )
    return payloads


async def start_post_interview(
    session: AsyncSession, runner: WorkflowRunner, interview: InterviewRow
) -> dict[str, str]:
    """Move the interview to GRADING and submit the grading chord plus the side tasks.

    The caller's transaction is committed first so worker tasks (which run in their own
    sessions, immediately for the in-process runner) see the ENDED/ABORTED state and are
    not blocked by row locks held here.
    """
    repo = InterviewRepository(session, RegionScope.unrestricted())
    aborted = interview.state == InterviewState.ABORTED.value
    await repo.transition(interview, InterviewState.GRADING)
    plan = await repo.latest_plan(interview.id)
    items = list(plan.items) if plan is not None else []
    await session.commit()

    interview_id = str(interview.id)
    runs: dict[str, str] = {}
    runs["grading"] = await runner.fan_out(
        "grading.topic",
        topic_payloads(interview, items),
        join_task="grading.synthesise",
        join_payload={"interview_id": interview_id, "aborted": aborted},
        idempotency_key=f"grading:{interview_id}",
    )
    for task in ("integrity.summarise", "idv.finalise", "recording.finalise"):
        runs[task] = await runner.submit(
            task, {"interview_id": interview_id}, idempotency_key=f"{task}:{interview_id}"
        )
    for name, run_id in runs.items():
        status = await runner.status(run_id)
        if status.state == "failed":
            log.error("post-interview task failed: %s (%s)", name, status.error)
    # The in-process runner has already changed the row in another session.
    await session.refresh(interview)
    log.info("post-interview fan-out submitted", extra={"interview_id": interview_id})
    return runs
