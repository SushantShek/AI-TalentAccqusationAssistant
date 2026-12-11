"""Celery application built from settings.

Run a worker with ``celery -A interview_agent.workers.celery_app worker -l info`` (all
queues) or ``-Q grading,parsing`` to dedicate processes. Tasks are late-acknowledged and
idempotent (keyed by interview id), so a worker crash only means a re-run.
"""

from __future__ import annotations

from celery import Celery
from celery.schedules import crontab
from kombu import Queue

from interview_agent.config import get_settings

settings = get_settings()

celery_app = Celery(
    "interview_agent",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["interview_agent.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_track_started=True,
    result_expires=24 * 60 * 60,
    result_extended=True,
    task_default_queue="default",
    # Declare every routed queue so a plain `celery worker` (no -Q) consumes all of them.
    # Without this Celery only listens on `default` and parse/plan/grading tasks sit unread.
    task_queues=tuple(
        Queue(name) for name in ("default", "parsing", "planning", "grading", "maintenance")
    ),
    task_routes={
        "topic_sheet.parse": {"queue": "parsing"},
        "resume.parse": {"queue": "parsing"},
        "plan.generate": {"queue": "planning"},
        "grading.topic": {"queue": "grading"},
        "grading.synthesise": {"queue": "grading"},
        "integrity.summarise": {"queue": "grading"},
        "idv.finalise": {"queue": "default"},
        "recording.finalise": {"queue": "default"},
        "retention.sweep": {"queue": "maintenance"},
    },
    beat_schedule={
        "retention-sweep-nightly": {
            "task": "retention.sweep",
            "schedule": crontab(hour=2, minute=0),
            "args": [{}],
        }
    },
    broker_connection_retry_on_startup=True,
)
