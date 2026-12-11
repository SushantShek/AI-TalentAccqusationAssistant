"""Celery implementation of :class:`WorkflowRunner`: ``submit`` -> ``apply_async``,
``fan_out`` -> chord with the join task, ``status`` -> ``AsyncResult``.

Tasks are addressed by name through signatures, so a worker process that has the task
registered locally (or eager mode in tests) executes it directly while the API only needs
the broker.
"""

from __future__ import annotations

import asyncio
from typing import Any

from interview_agent.providers.base import WorkflowRunner, WorkflowStatus

_STATE_MAP = {
    "PENDING": "pending",
    "RECEIVED": "running",
    "STARTED": "running",
    "RETRY": "running",
    "SUCCESS": "succeeded",
    "FAILURE": "failed",
    "REVOKED": "failed",
}


class CeleryWorkflowRunner(WorkflowRunner):
    name = "celery"

    def __init__(self, app: Any | None = None) -> None:
        self._app = app

    @property
    def app(self) -> Any:
        if self._app is None:
            from interview_agent.workers.celery_app import celery_app

            self._app = celery_app
        return self._app

    async def submit(
        self, task_name: str, payload: dict[str, Any], *, idempotency_key: str | None = None
    ) -> str:
        signature = self.app.signature(task_name, args=[payload])
        result = await asyncio.to_thread(signature.apply_async, task_id=idempotency_key)
        return str(result.id)

    async def fan_out(
        self,
        task_name: str,
        payloads: list[dict[str, Any]],
        *,
        join_task: str | None = None,
        join_payload: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> str:
        import celery

        header = [self.app.signature(task_name, args=[p]) for p in payloads]
        if join_task is None:
            result = await asyncio.to_thread(lambda: celery.group(header).apply_async())
            return str(result.id)
        if not header:
            # An empty chord header never fires its body; run the join directly.
            join_signature = self.app.signature(join_task, args=[[], join_payload or {}])
            result = await asyncio.to_thread(join_signature.apply_async, task_id=idempotency_key)
            return str(result.id)
        body = self.app.signature(join_task, args=[join_payload or {}])
        result = await asyncio.to_thread(
            lambda: celery.chord(header)(body, task_id=idempotency_key)
        )
        return str(result.id)

    async def status(self, run_id: str) -> WorkflowStatus:
        import celery.result

        def _read() -> WorkflowStatus:
            result = celery.result.AsyncResult(run_id, app=self.app)
            state = _STATE_MAP.get(result.state, "unknown")
            if state == "succeeded":
                value = result.result
                return WorkflowStatus(
                    run_id=run_id,
                    state="succeeded",
                    result=value if isinstance(value, dict) else {"result": value},
                )
            if state == "failed":
                return WorkflowStatus(run_id=run_id, state="failed", error=str(result.result))
            return WorkflowStatus(run_id=run_id, state=state)

        return await asyncio.to_thread(_read)
