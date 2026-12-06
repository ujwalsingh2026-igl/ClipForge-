"""Human-only clip approval, rejection, revocation, and publishing eligibility endpoints."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, status
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import AuthContext, api_error, require_human_actor, require_role
from app.db.session import get_db
from app.models.agentic import QualityEvaluation
from app.models.core import Approval, CandidateClip, GeneratedClip, SocialAccount
from app.schemas.common import StrictSchema
from app.services.audit import record_audit

router = APIRouter(tags=["approvals"])


class ApproveClipRequest(StrictSchema):
    content_hash: str = Field(min_length=8, max_length=64)
    stage: Literal["review", "publish"] = "review"
    destination_platform: Literal["youtube", "instagram", "tiktok"] | None = None
    social_account_id: str | None = None
    notes: str | None = Field(default=None, max_length=1000)
    checklist: dict[str, bool] = Field(default_factory=dict)
    acknowledge_flags: bool = False


class RejectClipRequest(StrictSchema):
    reason_codes: list[str] = Field(min_length=1)
    notes: str | None = Field(default=None, max_length=1000)
    regenerate: bool = False


class BulkReviewRequest(StrictSchema):
    clip_ids: list[str] = Field(min_length=1, max_length=50)
    decision: Literal["approved", "rejected"]
    content_hashes: dict[str, str]
    reason_codes: list[str] = Field(default_factory=list)


@router.post("/clips/{clip_id}/approve")
async def approve_clip(
    clip_id: str,
    payload: ApproveClipRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_human_actor("reviewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    clip = (
        await db.execute(
            select(GeneratedClip).where(
                GeneratedClip.id == clip_id, GeneratedClip.organization_id == ctx.org_id, GeneratedClip.deleted_at.is_(None)
            )
        )
    ).scalar_one_or_none()
    if clip is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Clip not found.", req_id)

    if not clip.content_hash or clip.content_hash != payload.content_hash:
        raise api_error(
            status.HTTP_409_CONFLICT,
            "stale_version",
            "Clip content_hash has changed since viewing; reload the latest version before approving.",
            req_id,
        )

    # Low-confidence / sensitive flag check
    cand = (
        await db.execute(select(CandidateClip).where(CandidateClip.id == clip.candidate_id))
    ).scalar_one_or_none() if clip.candidate_id else None
    is_flagged = clip.degraded or (cand is not None and (float(cand.confidence) < 0.5 or "sensitive" in (cand.flags or [])))
    if is_flagged and not payload.acknowledge_flags:
        raise api_error(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "flag_acknowledgement_required",
            "Low-confidence, degraded, or flagged clips require explicit acknowledge_flags=true.",
            req_id,
        )

    if payload.stage == "publish":
        if not payload.destination_platform or not payload.social_account_id:
            raise api_error(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "destination_required",
                "Publish-stage approval must specify destination_platform and social_account_id.",
                req_id,
            )
        acct = (
            await db.execute(
                select(SocialAccount).where(
                    SocialAccount.id == payload.social_account_id,
                    SocialAccount.organization_id == ctx.org_id,
                    SocialAccount.platform == payload.destination_platform,
                )
            )
        ).scalar_one_or_none()
        if acct is None or acct.status != "active":
            raise api_error(
                status.HTTP_409_CONFLICT,
                "account_not_active",
                "Target social account is missing or not active.",
                req_id,
            )

    now = datetime.now(UTC)
    appr = Approval(
        clip_id=clip.id,
        content_hash=clip.content_hash,
        decision="approved",
        stage=payload.stage,
        actor_type="human",
        destination_platform=payload.destination_platform,
        social_account_id=payload.social_account_id,
        notes=payload.notes,
        checklist=payload.checklist,
        decided_by=ctx.user_id,
        decided_at=now,
    )
    db.add(appr)
    clip.status = "approved"
    await record_audit(
        db,
        action=f"clip.approve.{payload.stage}",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="generated_clip",
        entity_id=clip.id,
        metadata={"content_hash": clip.content_hash, "destination": payload.destination_platform},
    )
    await db.commit()
    return {
        "approval_id": appr.id,
        "decision": appr.decision,
        "stage": appr.stage,
        "actor_type": appr.actor_type,
        "content_hash": appr.content_hash,
        "destination_platform": appr.destination_platform,
        "social_account_id": appr.social_account_id,
        "decided_by": appr.decided_by,
        "decided_at": appr.decided_at,
        "undo_until": now + timedelta(seconds=10),
    }


@router.post("/clips/{clip_id}/reject")
async def reject_clip(
    clip_id: str,
    payload: RejectClipRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_human_actor("reviewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    clip = (
        await db.execute(
            select(GeneratedClip).where(
                GeneratedClip.id == clip_id, GeneratedClip.organization_id == ctx.org_id, GeneratedClip.deleted_at.is_(None)
            )
        )
    ).scalar_one_or_none()
    if clip is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Clip not found.", req_id)

    appr = Approval(
        clip_id=clip.id,
        content_hash=clip.content_hash or "unhashed",
        decision="rejected",
        stage="review",
        actor_type="human",
        reason_codes=payload.reason_codes,
        notes=payload.notes,
        decided_by=ctx.user_id,
    )
    db.add(appr)
    clip.status = "rejected"
    await record_audit(
        db,
        action="clip.reject",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="generated_clip",
        entity_id=clip.id,
        metadata={"reason_codes": payload.reason_codes},
    )
    await db.commit()
    return {"approval_id": appr.id, "decision": "rejected", "reason_codes": payload.reason_codes}


@router.post("/clips/{clip_id}/approval/revoke")
async def revoke_approval(
    clip_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_human_actor("reviewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    clip = (
        await db.execute(select(GeneratedClip).where(GeneratedClip.id == clip_id, GeneratedClip.organization_id == ctx.org_id))
    ).scalar_one_or_none()
    if clip is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Clip not found.", req_id)
    rows = (
        await db.execute(select(Approval).where(Approval.clip_id == clip.id, Approval.revoked_at.is_(None)))
    ).scalars().all()
    now = datetime.now(UTC)
    for r in rows:
        r.revoked_at = now
    if clip.status == "approved":
        clip.status = "ready_for_review"
    await record_audit(
        db,
        action="clip.approval_revoked",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="generated_clip",
        entity_id=clip.id,
    )
    await db.commit()
    return {"revoked_count": len(rows)}


@router.post("/clips/bulk-review")
async def bulk_review_clips(
    payload: BulkReviewRequest,
    ctx: Annotated[AuthContext, Depends(require_human_actor("reviewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    processed: list[str] = []
    skipped: list[dict[str, str]] = []
    for cid in payload.clip_ids:
        clip = (
            await db.execute(
                select(GeneratedClip).where(GeneratedClip.id == cid, GeneratedClip.organization_id == ctx.org_id)
            )
        ).scalar_one_or_none()
        if clip is None:
            skipped.append({"clip_id": cid, "reason": "not_found"})
            continue
        if clip.degraded:
            skipped.append({"clip_id": cid, "reason": "degraded_clip_requires_individual_review"})
            continue
        if clip.content_hash != payload.content_hashes.get(cid):
            skipped.append({"clip_id": cid, "reason": "stale_version"})
            continue
        db.add(
            Approval(
                clip_id=clip.id,
                content_hash=clip.content_hash or "",
                decision=payload.decision,
                stage="review",
                actor_type="human",
                reason_codes=payload.reason_codes,
                decided_by=ctx.user_id,
            )
        )
        clip.status = "approved" if payload.decision == "approved" else "rejected"
        processed.append(cid)
    await db.commit()
    return {"processed": processed, "skipped": skipped}


@router.get("/clips/{clip_id}/publishing-eligibility")
async def get_publishing_eligibility(
    clip_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    social_account_id: str | None = None,
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    clip = (
        await db.execute(select(GeneratedClip).where(GeneratedClip.id == clip_id, GeneratedClip.organization_id == ctx.org_id))
    ).scalar_one_or_none()
    if clip is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Clip not found.", req_id)

    latest_qc = (
        await db.execute(
            select(QualityEvaluation)
            .where(QualityEvaluation.clip_id == clip.id, QualityEvaluation.content_hash == (clip.content_hash or ""))
            .order_by(QualityEvaluation.created_at.desc())
        )
    ).scalars().first()
    qc_passed = latest_qc is not None and latest_qc.verdict == "pass"

    review_appr = (
        await db.execute(
            select(Approval).where(
                Approval.clip_id == clip.id,
                Approval.actor_type == "human",
                Approval.decision == "approved",
                Approval.revoked_at.is_(None),
                Approval.content_hash == (clip.content_hash or ""),
            )
        )
    ).scalars().first()

    pub_stmt = select(Approval).where(
        Approval.clip_id == clip.id,
        Approval.actor_type == "human",
        Approval.decision == "approved",
        Approval.stage == "publish",
        Approval.revoked_at.is_(None),
        Approval.content_hash == (clip.content_hash or ""),
    )
    if social_account_id:
        pub_stmt = pub_stmt.where(Approval.social_account_id == social_account_id)
    pub_appr = (await db.execute(pub_stmt)).scalars().first()

    blocking: list[str] = []
    if clip.status == "rejected":
        blocking.append("clip_is_rejected")
    if review_appr is None:
        blocking.append("missing_human_review_approval_for_current_hash")
    if pub_appr is None:
        blocking.append("missing_human_publish_approval_for_destination")

    return {
        "clip_id": clip.id,
        "clip_version": clip.version,
        "content_hash": clip.content_hash,
        "eligible": len(blocking) == 0,
        "checks": {
            "qc_passed": qc_passed,
            "review_approved_current_hash": review_appr is not None,
            "publish_approved_for_destination": pub_appr is not None,
            "not_rejected": clip.status != "rejected",
        },
        "blocking_reasons": blocking,
    }
