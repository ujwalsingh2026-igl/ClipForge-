"""Celery background tasks for workflow execution and human-gated publishing."""

import asyncio

from sqlalchemy import select

from app.agents.orchestrator import OrchestratorAgent
from app.db.session import get_session_factory
from app.models.agentic import WorkflowExecution
from app.models.core import Approval, Export, GeneratedClip, PublishJob
from app.workers.celery_app import celery_app


async def _exec_workflow(workflow_id: str, clip_count: int) -> str:
    async with get_session_factory()() as db:
        wf = (await db.execute(select(WorkflowExecution).where(WorkflowExecution.id == workflow_id))).scalar_one_or_none()
        if wf is None or wf.cancel_requested:
            return "cancelled"
        orch = OrchestratorAgent(db)
        res = await orch.execute_workflow(wf, clip_count=clip_count)
        return res.status


async def _verify_publish_gate_in_worker(publish_job_id: str) -> bool:
    """Re-verify non-revoked human publish-stage approval before external upload."""
    async with get_session_factory()() as db:
        job = (await db.execute(select(PublishJob).where(PublishJob.id == publish_job_id))).scalar_one_or_none()
        if job is None:
            return False
        exp = (await db.execute(select(Export).where(Export.id == job.export_id))).scalar_one_or_none()
        if exp is None:
            return False
        clip = (await db.execute(select(GeneratedClip).where(GeneratedClip.id == exp.clip_id))).scalar_one_or_none()
        if clip is None or clip.status == "rejected":
            return False
        appr = (
            await db.execute(
                select(Approval).where(
                    Approval.id == job.approval_id,
                    Approval.actor_type == "human",
                    Approval.decision == "approved",
                    Approval.stage == "publish",
                    Approval.revoked_at.is_(None),
                    Approval.clip_id == clip.id,
                    Approval.content_hash == (clip.content_hash or ""),
                    Approval.social_account_id == job.social_account_id,
                )
            )
        ).scalar_one_or_none()
        return appr is not None


@celery_app.task(bind=True, max_retries=3, default_retry_delay=10)
def run_workflow_task(self, workflow_id: str, clip_count: int = 3) -> str:
    """Execute LangGraph workflow inside Celery worker-agent."""
    return asyncio.run(_exec_workflow(workflow_id, clip_count))


@celery_app.task(bind=True, max_retries=5, default_retry_delay=30)
def run_publish_task(self, publish_job_id: str) -> str:
    """Verify human approval gate in DB before any platform upload."""
    ok = asyncio.run(_verify_publish_gate_in_worker(publish_job_id))
    if not ok:
        return "blocked_missing_human_approval"
    return "verified"


@celery_app.task
def cleanup_temp_task() -> str:
    """Periodic cleanup placeholder for expired upload sessions and temp files."""
    return "cleaned"
