"""AI Cost, Token Usage, and Organization Budget Governance endpoints."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import AuthContext, api_error, require_role
from app.db.session import get_db
from app.models.agentic import CostRecord, ModelUsage, ProviderRateCard, TokenConsumption, WorkflowExecution
from app.models.core import Organization
from app.schemas.common import StrictSchema
from app.services.audit import record_audit

router = APIRouter(tags=["usage"])


class OrgBudgetUpdateRequest(StrictSchema):
    allow_cloud_ai: bool | None = None
    cloud_ai_data_policy: Literal["no_training_only", "free_tier_allowed"] | None = None
    max_job_budget_usd: float | None = Field(default=None, ge=0.0, le=100.0)
    monthly_ai_budget_usd: float | None = Field(default=None, ge=0.0, le=10000.0)
    max_concurrent_workflows: int | None = Field(default=None, ge=1, le=20)


@router.get("/usage/costs")
async def get_org_usage_costs(
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    usage_rows = (
        await db.execute(select(ModelUsage).where(ModelUsage.organization_id == ctx.org_id))
    ).scalars().all()
    tok_rows = (
        await db.execute(select(TokenConsumption).where(TokenConsumption.organization_id == ctx.org_id))
    ).scalars().all()
    cost_sum = (
        await db.execute(
            select(func.coalesce(func.sum(CostRecord.estimated_cost_usd), 0)).where(
                CostRecord.organization_id == ctx.org_id
            )
        )
    ).scalar_one()

    by_tier: dict[str, dict[str, int]] = {}
    tok_by_usage = {t.model_usage_id: t for t in tok_rows}
    for u in usage_rows:
        bucket = by_tier.setdefault(u.complexity_tier, {"requests": 0, "total_tokens": 0})
        bucket["requests"] += 1
        t = tok_by_usage.get(u.id)
        if t:
            bucket["total_tokens"] += int(t.total_tokens)

    cards = (await db.execute(select(ProviderRateCard))).scalars().all()
    return {
        "totals": {
            "requests": len(usage_rows),
            "cache_hits": sum(1 for u in usage_rows if u.cache_hit),
            "prompt_tokens": sum(int(t.prompt_tokens) for t in tok_rows),
            "cached_tokens": sum(int(t.cached_tokens) for t in tok_rows),
            "completion_tokens": sum(int(t.completion_tokens) for t in tok_rows),
            "total_tokens": sum(int(t.total_tokens) for t in tok_rows),
            "estimated_cost_usd": round(float(cost_sum or 0.0), 6),
            "cost_note": "Estimated from configured provider_rate_cards; unverified rates default to 0 until verified_at is set.",
        },
        "by_tier": [{"complexity_tier": k, **v} for k, v in by_tier.items()],
        "rate_cards": [
            {
                "provider": c.provider,
                "model_name": c.model_name,
                "complexity_tier": c.complexity_tier,
                "is_free_allowance": c.is_free_allowance,
                "allows_provider_training": c.allows_provider_training,
                "verified_at": c.verified_at.isoformat() if c.verified_at else None,
            }
            for c in cards
        ],
    }


@router.get("/workflows/{workflow_id}/usage")
async def get_workflow_usage(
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
    usage_rows = (await db.execute(select(ModelUsage).where(ModelUsage.workflow_id == wf.id))).scalars().all()
    return {
        "workflow_id": wf.id,
        "spent_cost_usd": float(wf.spent_cost_usd),
        "spent_tokens": int(wf.spent_tokens),
        "tool_calls_used": int(wf.tool_calls_used),
        "budget_policy": wf.budget_policy,
        "calls": [
            {
                "id": u.id,
                "provider": u.provider,
                "model_name": u.model_name,
                "complexity_tier": u.complexity_tier,
                "cache_hit": u.cache_hit,
                "status": u.status,
                "latency_ms": u.latency_ms,
            }
            for u in usage_rows
        ],
    }


@router.get("/orgs/budgets")
async def get_org_budgets(
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    org = (await db.execute(select(Organization).where(Organization.id == ctx.org_id))).scalar_one()
    s = org.settings or {}
    return {
        "organization_id": org.id,
        "allow_cloud_ai": s.get("allow_cloud_ai", True),
        "cloud_ai_data_policy": s.get("cloud_ai_data_policy", "no_training_only"),
        "max_job_budget_usd": s.get("max_job_budget_usd", 0.50),
        "monthly_ai_budget_usd": s.get("monthly_ai_budget_usd", 10.0),
        "max_concurrent_workflows": s.get("max_concurrent_workflows", 2),
    }


@router.patch("/orgs/budgets")
async def update_org_budgets(
    payload: OrgBudgetUpdateRequest,
    ctx: Annotated[AuthContext, Depends(require_role("admin"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    org = (await db.execute(select(Organization).where(Organization.id == ctx.org_id))).scalar_one()
    updated = dict(org.settings or {})
    for field in (
        "allow_cloud_ai",
        "cloud_ai_data_policy",
        "max_job_budget_usd",
        "monthly_ai_budget_usd",
        "max_concurrent_workflows",
    ):
        val = getattr(payload, field)
        if val is not None:
            updated[field] = val
    org.settings = updated
    await record_audit(
        db,
        action="org.budgets_updated",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="organization",
        entity_id=org.id,
        metadata=updated,
    )
    await db.commit()
    return await get_org_budgets(ctx, db)
