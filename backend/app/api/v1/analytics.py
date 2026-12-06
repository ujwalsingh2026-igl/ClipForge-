"""Analytics and Learning & Feedback Agent proposal endpoints."""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.specialists import LearningFeedbackAgent
from app.core.deps import AuthContext, api_error, require_human_actor, require_role
from app.db.session import get_db
from app.models.agentic import ScoringProposal, WorkflowExecution
from app.models.core import Approval, GeneratedClip, Organization, PublishedPost, SocialAccount
from app.services.audit import record_audit
from app.tools.clipforge_tools import build_clipforge_tool_registry

router = APIRouter(tags=["analytics"])


@router.get("/analytics/summary")
async def analytics_summary(
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    clips = (
        await db.execute(select(GeneratedClip).where(GeneratedClip.organization_id == ctx.org_id, GeneratedClip.deleted_at.is_(None)))
    ).scalars().all()
    approvals = (
        await db.execute(
            select(Approval)
            .join(GeneratedClip, GeneratedClip.id == Approval.clip_id)
            .where(GeneratedClip.organization_id == ctx.org_id)
        )
    ).scalars().all()
    posts = (
        await db.execute(
            select(PublishedPost)
            .join(SocialAccount, SocialAccount.id == PublishedPost.social_account_id)
            .where(SocialAccount.organization_id == ctx.org_id)
        )
    ).scalars().all()

    approved_cnt = sum(1 for a in approvals if a.decision == "approved")
    rejected_cnt = sum(1 for a in approvals if a.decision == "rejected")
    total_rev = approved_cnt + rejected_cnt
    return {
        "as_of": datetime.now(UTC).isoformat(),
        "source": "platform_and_internal_review",
        "totals": {
            "generated_clips": len(clips),
            "approved": approved_cnt,
            "rejected": rejected_cnt,
            "approval_rate": round(approved_cnt / total_rev, 3) if total_rev else 0.0,
            "published_posts": len(posts),
        },
        "note": "Heuristic scores estimate clip quality from content signals; they never predict views or virality.",
    }


@router.get("/learning/proposals")
async def list_learning_proposals(
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(ScoringProposal).where(ScoringProposal.organization_id == ctx.org_id).order_by(ScoringProposal.created_at.desc())
        )
    ).scalars().all()
    return {
        "items": [
            {
                "id": p.id,
                "status": p.status,
                "sample_size": p.sample_size,
                "current_weights": p.current_weights,
                "proposed_weights": p.proposed_weights,
                "insights_summary": p.insights_summary,
                "metrics_snapshot": p.metrics_snapshot,
                "created_at": p.created_at,
                "reviewed_at": p.reviewed_at,
            }
            for p in rows
        ]
    }


@router.post("/learning/proposals/run", status_code=status.HTTP_201_CREATED)
async def run_learning_agent(
    ctx: Annotated[AuthContext, Depends(require_role("admin"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    org = (await db.execute(select(Organization).where(Organization.id == ctx.org_id))).scalar_one()
    use_cloud = bool((org.settings or {}).get("allow_cloud_ai", True))
    wf = (
        await db.execute(select(WorkflowExecution).where(WorkflowExecution.organization_id == ctx.org_id))
    ).scalars().first()
    if wf is None:
        return {"message": "Run at least one workflow before generating learning proposals."}

    agent = LearningFeedbackAgent()
    tools = build_clipforge_tool_registry()
    res = await agent.run(
        db,
        tools,
        org_id=ctx.org_id,
        workflow_id=wf.id,
        user_id=ctx.user_id,
        use_cloud_ai=use_cloud,
    )
    await db.commit()
    return res


@router.post("/learning/proposals/{proposal_id}/activate")
async def activate_proposal(
    proposal_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_human_actor("admin"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    prop = (
        await db.execute(
            select(ScoringProposal).where(ScoringProposal.id == proposal_id, ScoringProposal.organization_id == ctx.org_id)
        )
    ).scalar_one_or_none()
    if prop is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Proposal not found.", req_id)
    prop.status = "activated"
    prop.reviewed_by = ctx.user_id
    prop.reviewed_at = datetime.now(UTC)

    org = (await db.execute(select(Organization).where(Organization.id == ctx.org_id))).scalar_one()
    org.settings = {**(org.settings or {}), "active_scoring_weights": prop.proposed_weights}
    await record_audit(
        db,
        action="learning.proposal_activated",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="scoring_proposal",
        entity_id=prop.id,
    )
    await db.commit()
    return {"id": prop.id, "status": prop.status}


@router.post("/learning/proposals/{proposal_id}/dismiss")
async def dismiss_proposal(
    proposal_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_human_actor("admin"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    prop = (
        await db.execute(
            select(ScoringProposal).where(ScoringProposal.id == proposal_id, ScoringProposal.organization_id == ctx.org_id)
        )
    ).scalar_one_or_none()
    if prop is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Proposal not found.", req_id)
    prop.status = "dismissed"
    prop.reviewed_by = ctx.user_id
    prop.reviewed_at = datetime.now(UTC)
    await db.commit()
    return {"id": prop.id, "status": prop.status}
