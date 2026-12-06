"""Workflow orchestration, agent monitoring, task status, and cancellation endpoints."""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Request, status
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.orchestrator import OrchestratorAgent
from app.core.config import get_settings
from app.core.deps import AuthContext, api_error, require_role
from app.db.session import get_db, get_session_factory
from app.models.agentic import (
    AgentDecision,
    AgentExecution,
    AgentTask,
    ToolExecution,
    WorkflowCheckpoint,
    WorkflowExecution,
)
from app.models.core import Organization, ProcessingJob, VideoSource
from app.schemas.common import StrictSchema
from app.services.audit import record_audit

router = APIRouter(tags=["workflows"])


class WorkflowSettingsInput(StrictSchema):
    clip_count: int = Field(default=3, ge=1, le=30)
    min_duration_s: int = Field(default=15, ge=5, le=90)
    max_duration_s: int = Field(default=60, ge=5, le=90)
    template_id: str | None = None
    target_platforms: list[str] = Field(default_factory=lambda: ["tiktok", "youtube_shorts"])
    scoring_profile: str = "default_v1"
    run_async: bool = False


class BudgetPolicyInput(StrictSchema):
    max_cost_usd: float = Field(default=0.50, ge=0.0, le=100.0)
    max_tokens: int = Field(default=60000, ge=1000, le=500000)
    max_tool_calls: int = Field(default=120, ge=5, le=500)
    max_qc_revisions_per_clip: int = Field(default=2, ge=0, le=3)
    max_wall_clock_s: int = Field(default=1800, ge=60, le=14400)


class CreateWorkflowRequest(StrictSchema):
    execution_mode: Literal["agentic", "classic_fallback"] = "agentic"
    settings: WorkflowSettingsInput = Field(default_factory=WorkflowSettingsInput)
    budget_policy: BudgetPolicyInput = Field(default_factory=BudgetPolicyInput)


class ResumeWorkflowRequest(StrictSchema):
    action: Literal["increase_budget", "switch_to_classic", "continue"]
    new_max_cost_usd: float | None = Field(default=None, ge=0.0, le=100.0)
    new_max_tokens: int | None = Field(default=None, ge=1000, le=500000)


def _wf_to_dict(wf: WorkflowExecution) -> dict[str, Any]:
    policy = wf.budget_policy or {}
    return {
        "id": wf.id,
        "source_id": wf.source_id,
        "project_id": wf.project_id,
        "execution_mode": wf.execution_mode,
        "status": wf.status,
        "current_node": wf.current_node,
        "budget": {
            "max_cost_usd": policy.get("max_cost_usd", 0.5),
            "spent_cost_usd": float(wf.spent_cost_usd),
            "max_tokens": policy.get("max_tokens", 60000),
            "spent_tokens": int(wf.spent_tokens),
            "tool_calls_used": int(wf.tool_calls_used),
            "max_tool_calls": policy.get("max_tool_calls", 120),
        },
        "degraded_flags": wf.degraded_flags or [],
        "cancel_requested": wf.cancel_requested,
        "error_code": wf.error_code,
        "error_message": wf.error_message,
        "started_at": wf.started_at,
        "paused_at": wf.paused_at,
        "finished_at": wf.finished_at,
        "created_at": wf.created_at,
    }


async def _run_workflow_bg(wf_id: str, settings: WorkflowSettingsInput) -> None:
    async with get_session_factory()() as db:
        wf = (await db.execute(select(WorkflowExecution).where(WorkflowExecution.id == wf_id))).scalar_one_or_none()
        if wf and not wf.cancel_requested:
            orch = OrchestratorAgent(db)
            await orch.execute_workflow(
                wf,
                clip_count=settings.clip_count,
                min_duration_s=settings.min_duration_s,
                max_duration_s=settings.max_duration_s,
                template_id=settings.template_id,
            )


@router.post("/sources/{source_id}/workflows", status_code=status.HTTP_202_ACCEPTED)
async def create_workflow(
    source_id: str,
    payload: CreateWorkflowRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    if payload.settings.min_duration_s > payload.settings.max_duration_s:
        raise api_error(status.HTTP_422_UNPROCESSABLE_ENTITY, "validation_error", "min_duration_s cannot exceed max_duration_s.", req_id)

    if idempotency_key:
        existing = (
            await db.execute(
                select(WorkflowExecution).where(
                    WorkflowExecution.organization_id == ctx.org_id,
                    WorkflowExecution.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            return _wf_to_dict(existing)

    src = (
        await db.execute(
            select(VideoSource).where(
                VideoSource.id == source_id, VideoSource.organization_id == ctx.org_id, VideoSource.deleted_at.is_(None)
            )
        )
    ).scalar_one_or_none()
    if src is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Source not found.", req_id)
    if src.status not in {"ready", "analyzed"}:
        raise api_error(status.HTTP_409_CONFLICT, "source_not_ready", "Source must be ready before processing.", req_id)

    org = (await db.execute(select(Organization).where(Organization.id == ctx.org_id))).scalar_one()
    org_max_cost = float((org.settings or {}).get("max_job_budget_usd", 5.0))
    if payload.budget_policy.max_cost_usd > org_max_cost:
        raise api_error(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "budget_exceeds_org_limit",
            f"Requested max_cost_usd exceeds org ceiling ({org_max_cost}).",
            req_id,
        )

    active_count = (
        await db.execute(
            select(func.count(WorkflowExecution.id)).where(
                WorkflowExecution.organization_id == ctx.org_id,
                WorkflowExecution.status.in_(["queued", "running", "waiting_worker"]),
            )
        )
    ).scalar_one()
    max_conc = int((org.settings or {}).get("max_concurrent_workflows", get_settings().default_org_max_concurrent_workflows))
    if active_count >= max_conc:
        raise api_error(status.HTTP_429_TOO_MANY_REQUESTS, "concurrency_limit", "Max concurrent workflows reached.", req_id)

    wf = WorkflowExecution(
        organization_id=ctx.org_id,
        project_id=src.project_id,
        source_id=src.id,
        execution_mode=payload.execution_mode,
        status="queued",
        current_node="initialize_workflow",
        budget_policy=payload.budget_policy.model_dump(),
        idempotency_key=idempotency_key,
        created_by=ctx.user_id,
    )
    db.add(wf)
    await db.flush()
    await record_audit(
        db,
        action="workflow.create",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="workflow_execution",
        entity_id=wf.id,
        metadata={"mode": payload.execution_mode},
    )
    await db.commit()
    await db.refresh(wf)

    if payload.settings.run_async:
        background_tasks.add_task(_run_workflow_bg, wf.id, payload.settings)
        return _wf_to_dict(wf)

    orch = OrchestratorAgent(db)
    wf = await orch.execute_workflow(
        wf,
        clip_count=payload.settings.clip_count,
        min_duration_s=payload.settings.min_duration_s,
        max_duration_s=payload.settings.max_duration_s,
        template_id=payload.settings.template_id,
    )
    return _wf_to_dict(wf)


@router.post("/sources/{source_id}/process", status_code=status.HTTP_202_ACCEPTED)
async def legacy_process_source(
    source_id: str,
    payload: CreateWorkflowRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    """Backward-compatible v1.1 endpoint delegating to LangGraph workflow creation."""
    return await create_workflow(source_id, payload, request, background_tasks, ctx, db, idempotency_key)


@router.get("/workflows")
async def list_workflows(
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    source_id: str | None = None,
    status_filter: str | None = None,
) -> dict[str, Any]:
    stmt = select(WorkflowExecution).where(WorkflowExecution.organization_id == ctx.org_id)
    if source_id:
        stmt = stmt.where(WorkflowExecution.source_id == source_id)
    if status_filter:
        stmt = stmt.where(WorkflowExecution.status == status_filter)
    rows = (await db.execute(stmt.order_by(WorkflowExecution.created_at.desc()).limit(50))).scalars().all()
    return {"items": [_wf_to_dict(r) for r in rows], "next_cursor": None}


@router.get("/workflows/{workflow_id}")
async def get_workflow(
    workflow_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    wf = (
        await db.execute(
            select(WorkflowExecution).where(WorkflowExecution.id == workflow_id, WorkflowExecution.organization_id == ctx.org_id)
        )
    ).scalar_one_or_none()
    if wf is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Workflow not found.", req_id)
    cp_count = (
        await db.execute(select(func.count(WorkflowCheckpoint.id)).where(WorkflowCheckpoint.workflow_id == wf.id))
    ).scalar_one()
    res = _wf_to_dict(wf)
    res["checkpoints_count"] = cp_count
    return res


@router.post("/workflows/{workflow_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
async def cancel_workflow(
    workflow_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    wf = (
        await db.execute(
            select(WorkflowExecution).where(WorkflowExecution.id == workflow_id, WorkflowExecution.organization_id == ctx.org_id)
        )
    ).scalar_one_or_none()
    if wf is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Workflow not found.", req_id)
    wf.cancel_requested = True
    if wf.status in {"queued", "paused_budget", "paused_human", "waiting_worker"}:
        wf.status = "cancelled"
        wf.finished_at = datetime.now(UTC)
    else:
        wf.status = "cancelling"
    await record_audit(
        db,
        action="workflow.cancel",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="workflow_execution",
        entity_id=wf.id,
    )
    await db.commit()
    return _wf_to_dict(wf)


@router.post("/workflows/{workflow_id}/resume")
async def resume_workflow(
    workflow_id: str,
    payload: ResumeWorkflowRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    wf = (
        await db.execute(
            select(WorkflowExecution).where(WorkflowExecution.id == workflow_id, WorkflowExecution.organization_id == ctx.org_id)
        )
    ).scalar_one_or_none()
    if wf is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Workflow not found.", req_id)
    if wf.status in {"completed", "cancelled"}:
        raise api_error(status.HTTP_409_CONFLICT, "invalid_state", f"Cannot resume workflow in state '{wf.status}'.", req_id)

    policy = dict(wf.budget_policy or {})
    if payload.action == "increase_budget":
        if payload.new_max_cost_usd is not None:
            policy["max_cost_usd"] = payload.new_max_cost_usd
        if payload.new_max_tokens is not None:
            policy["max_tokens"] = payload.new_max_tokens
        wf.budget_policy = policy
    elif payload.action == "switch_to_classic":
        wf.execution_mode = "classic_fallback"

    wf.error_code = None
    wf.error_message = None
    await db.commit()

    orch = OrchestratorAgent(db)
    wf = await orch.execute_workflow(wf)
    return _wf_to_dict(wf)


@router.get("/workflows/{workflow_id}/executions")
async def list_workflow_executions(
    workflow_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    wf = (
        await db.execute(
            select(WorkflowExecution).where(WorkflowExecution.id == workflow_id, WorkflowExecution.organization_id == ctx.org_id)
        )
    ).scalar_one_or_none()
    if wf is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Workflow not found.", req_id)

    execs = (
        await db.execute(
            select(AgentExecution).where(AgentExecution.workflow_id == wf.id).order_by(AgentExecution.started_at)
        )
    ).scalars().all()
    return {
        "items": [
            {
                "id": e.id,
                "agent_definition_id": e.agent_definition_id,
                "node_name": e.node_name,
                "attempt": e.attempt,
                "status": e.status,
                "duration_ms": e.duration_ms,
                "error_code": e.error_code,
                "started_at": e.started_at,
                "finished_at": e.finished_at,
            }
            for e in execs
        ]
    }


@router.get("/agents/executions/{execution_id}")
async def get_agent_execution(
    execution_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    ex = (
        await db.execute(
            select(AgentExecution).where(AgentExecution.id == execution_id, AgentExecution.organization_id == ctx.org_id)
        )
    ).scalar_one_or_none()
    if ex is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Agent execution not found.", req_id)
    decisions = (
        await db.execute(select(AgentDecision).where(AgentDecision.agent_execution_id == ex.id))
    ).scalars().all()
    return {
        "id": ex.id,
        "workflow_id": ex.workflow_id,
        "node_name": ex.node_name,
        "status": ex.status,
        "duration_ms": ex.duration_ms,
        "decisions": [
            {
                "id": d.id,
                "decision_type": d.decision_type,
                "rationale": d.rationale,
                "confidence": float(d.confidence) if d.confidence is not None else None,
                "structured_output": d.structured_output,
            }
            for d in decisions
        ],
    }


@router.get("/workflows/{workflow_id}/logs")
async def get_workflow_logs(
    workflow_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    wf = (
        await db.execute(
            select(WorkflowExecution).where(WorkflowExecution.id == workflow_id, WorkflowExecution.organization_id == ctx.org_id)
        )
    ).scalar_one_or_none()
    if wf is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Workflow not found.", req_id)

    decisions = (
        await db.execute(select(AgentDecision).where(AgentDecision.workflow_id == wf.id).order_by(AgentDecision.created_at))
    ).scalars().all()
    tools = (
        await db.execute(select(ToolExecution).where(ToolExecution.workflow_id == wf.id).order_by(ToolExecution.created_at))
    ).scalars().all()
    return {
        "decisions": [
            {
                "id": d.id,
                "decision_type": d.decision_type,
                "entity_type": d.entity_type,
                "entity_id": d.entity_id,
                "rationale": d.rationale,
                "confidence": float(d.confidence) if d.confidence is not None else None,
                "created_at": d.created_at,
            }
            for d in decisions
        ],
        "tool_executions": [
            {
                "id": t.id,
                "tool_id": t.tool_id,
                "permission_granted": t.permission_granted,
                "status": t.status,
                "latency_ms": t.latency_ms,
                "error_code": t.error_code,
                "created_at": t.created_at,
            }
            for t in tools
        ],
    }


@router.get("/workflows/{workflow_id}/tasks")
async def list_workflow_tasks(
    workflow_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    wf = (
        await db.execute(
            select(WorkflowExecution).where(WorkflowExecution.id == workflow_id, WorkflowExecution.organization_id == ctx.org_id)
        )
    ).scalar_one_or_none()
    if wf is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Workflow not found.", req_id)
    tasks = (await db.execute(select(AgentTask).where(AgentTask.workflow_id == wf.id))).scalars().all()
    jobs = (await db.execute(select(ProcessingJob).where(ProcessingJob.workflow_id == wf.id))).scalars().all()
    return {
        "agent_tasks": [{"id": t.id, "task_type": t.task_type, "status": t.status, "clip_id": t.clip_id} for t in tasks],
        "processing_jobs": [{"id": j.id, "type": j.type, "status": j.status, "progress": j.progress, "stage": j.stage} for j in jobs],
    }


@router.get("/tasks/{task_id}")
async def get_task_status(
    task_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    task = (
        await db.execute(select(AgentTask).where(AgentTask.id == task_id, AgentTask.organization_id == ctx.org_id))
    ).scalar_one_or_none()
    if task is None:
        job = (
            await db.execute(
                select(ProcessingJob).where(ProcessingJob.id == task_id, ProcessingJob.organization_id == ctx.org_id)
            )
        ).scalar_one_or_none()
        if job is None:
            raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Task not found.", req_id)
        return {"id": job.id, "kind": "processing_job", "type": job.type, "status": job.status, "progress": job.progress}
    return {"id": task.id, "kind": "agent_task", "task_type": task.task_type, "status": task.status, "result": task.result_summary}
