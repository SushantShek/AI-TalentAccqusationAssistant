"""In-process workflow runner: executes registered task callables immediately.

Used by tests and by ``WORKFLOW_RUNNER=inprocess`` in dev. The Celery runner has the
same interface; task registration is shared through :data:`TASK_REGISTRY`.
"""

from __future__ import annotations

import asyncio
import inspect
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from interview_agent.providers.base import WorkflowRunner, WorkflowStatus

TaskFn = Callable[[dict[str, Any]], Awaitable[dict[str, Any]] | dict[str, Any]]

TASK_REGISTRY: dict[str, TaskFn] = {}


def register_task(name: str) -> Callable[[TaskFn], TaskFn]:
    def decorator(fn: TaskFn) -> TaskFn:
        TASK_REGISTRY[name] = fn
        return fn

    return decorator


async def run_task(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    fn = TASK_REGISTRY[name]
    result = fn(payload)
    if inspect.isawaitable(result):
        return await result
    return result


class InProcessWorkflowRunner(WorkflowRunner):
    name = "inprocess"

    def __init__(self) -> None:
        self._runs: dict[str, WorkflowStatus] = {}

    async def submit(
        self, task_name: str, payload: dict[str, Any], *, idempotency_key: str | None = None
    ) -> str:
        run_id = idempotency_key or str(uuid.uuid4())
        if run_id in self._runs and self._runs[run_id].state == "succeeded":
            return run_id
        try:
            result = await run_task(task_name, payload)
            self._runs[run_id] = WorkflowStatus(run_id=run_id, state="succeeded", result=result)
        except Exception as exc:
            self._runs[run_id] = WorkflowStatus(run_id=run_id, state="failed", error=str(exc))
        return run_id

    async def fan_out(
        self,
        task_name: str,
        payloads: list[dict[str, Any]],
        *,
        join_task: str | None = None,
        join_payload: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> str:
        run_id = idempotency_key or str(uuid.uuid4())
        try:
            results = await asyncio.gather(*(run_task(task_name, p) for p in payloads))
            joined: dict[str, Any] = {"results": list(results)}
            if join_task:
                joined = await run_task(
                    join_task, {**(join_payload or {}), "results": list(results)}
                )
            self._runs[run_id] = WorkflowStatus(run_id=run_id, state="succeeded", result=joined)
        except Exception as exc:
            self._runs[run_id] = WorkflowStatus(run_id=run_id, state="failed", error=str(exc))
        return run_id

    async def status(self, run_id: str) -> WorkflowStatus:
        return self._runs.get(run_id, WorkflowStatus(run_id=run_id, state="unknown"))
