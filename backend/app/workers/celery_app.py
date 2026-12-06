"""Celery application configured with JSON serialization, acks_late, and queue routing."""

from celery import Celery

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "clipforge",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_always_eager=settings.celery_task_always_eager,
    task_routes={
        "app.workers.tasks.run_workflow_task": {"queue": "agent"},
        "app.workers.tasks.run_publish_task": {"queue": "publish"},
        "app.workers.tasks.cleanup_temp_task": {"queue": "default"},
    },
)
