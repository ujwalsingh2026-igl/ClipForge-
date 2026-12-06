"""Publishing integrations, PublisherAdapter, and non-bypassable publish-gate endpoints."""

from abc import ABC, abstractmethod
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, status
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import AuthContext, api_error, require_human_actor, require_role
from app.core.security import encrypt_secret
from app.db.session import get_db
from app.models.agentic import PublishingAttempt
from app.models.core import Approval, Export, GeneratedClip, PublishedPost, PublishJob, SocialAccount
from app.schemas.common import StrictSchema
from app.services.audit import record_audit

router = APIRouter(tags=["publishing"])


class PublisherAdapter(ABC):
    """Interface for official platform publishing adapters (YouTube, Instagram, TikTok)."""

    platform: str

    @abstractmethod
    async def publish(self, *, job: PublishJob, account: SocialAccount, export: Export) -> dict[str, Any]:
        """Execute upload via official OAuth API (disabled until app review)."""


class SandboxedStubPublisherAdapter(PublisherAdapter):
    """Safe feature-flagged adapter documenting external API boundary until OAuth app review."""

    def __init__(self, platform: str) -> None:
        self.platform = platform

    async def publish(self, *, job: PublishJob, account: SocialAccount, export: Export) -> dict[str, Any]:
        if not get_settings().enable_social_publishing:
            return {
                "status": "paused",
                "error_code": "publishing_disabled_unreviewed_app",
                "error_message": f"{self.platform} publishing is feature-flagged off until official app review; download export ZIP for manual upload.",
            }
        return {
            "status": "published",
            "external_post_id": f"{self.platform}_{job.id[:12]}",
            "url": f"https://{self.platform}.example.com/shorts/{job.id[:12]}",
        }


class ConnectAccountRequest(StrictSchema):
    platform: Literal["youtube", "instagram", "tiktok"]
    external_account_id: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    access_token: str = Field(min_length=8, max_length=2048)


class ComplianceChecklist(StrictSchema):
    rights_confirmed: bool
    no_third_party_music: bool
    ai_disclosure_set: bool


class CreatePublishJobRequest(StrictSchema):
    export_id: str
    social_account_id: str
    approval_id: str
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=5000)
    hashtags: list[str] = Field(default_factory=list)
    visibility: Literal["private", "unlisted", "public"] = "private"
    scheduled_at: datetime | None = None
    compliance: ComplianceChecklist
    content_hash: str = Field(min_length=8, max_length=64)


@router.get("/social-accounts")
async def list_social_accounts(
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    rows = (
        await db.execute(select(SocialAccount).where(SocialAccount.organization_id == ctx.org_id))
    ).scalars().all()
    return {
        "items": [
            {
                "id": a.id,
                "platform": a.platform,
                "external_account_id": a.external_account_id,
                "display_name": a.display_name,
                "status": a.status,
                "app_review_state": a.app_review_state,
                "created_at": a.created_at,
            }
            for a in rows
        ]
    }


@router.post("/social-accounts/connect", status_code=status.HTTP_201_CREATED)
async def connect_social_account(
    payload: ConnectAccountRequest,
    ctx: Annotated[AuthContext, Depends(require_human_actor("admin"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    acct = SocialAccount(
        organization_id=ctx.org_id,
        platform=payload.platform,
        external_account_id=payload.external_account_id,
        display_name=payload.display_name,
        scopes=["upload"],
        access_token_enc=encrypt_secret(payload.access_token),
        status="active",
        app_review_state="unaudited_private_only",
        connected_by=ctx.user_id,
    )
    db.add(acct)
    await record_audit(
        db,
        action="social_account.connect",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="social_account",
        metadata={"platform": payload.platform},
    )
    await db.commit()
    return {"id": acct.id, "platform": acct.platform, "display_name": acct.display_name, "status": acct.status}


@router.delete("/social-accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect_social_account(
    account_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_human_actor("admin"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    req_id = getattr(request.state, "request_id", "req")
    acct = (
        await db.execute(
            select(SocialAccount).where(SocialAccount.id == account_id, SocialAccount.organization_id == ctx.org_id)
        )
    ).scalar_one_or_none()
    if acct is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Social account not found.", req_id)
    acct.status = "revoked"
    await db.commit()


@router.post("/publish-jobs", status_code=status.HTTP_201_CREATED)
async def create_publish_job(
    payload: CreatePublishJobRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_human_actor("admin"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    """Create publish job ONLY if non-revoked human publish-stage approval matches exact hash & destination."""
    req_id = getattr(request.state, "request_id", "req")
    if not (payload.compliance.rights_confirmed and payload.compliance.no_third_party_music and payload.compliance.ai_disclosure_set):
        raise api_error(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "compliance_incomplete",
            "All compliance checklist confirmations must be true.",
            req_id,
        )

    exp = (
        await db.execute(select(Export).where(Export.id == payload.export_id, Export.organization_id == ctx.org_id))
    ).scalar_one_or_none()
    if exp is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Export not found.", req_id)

    clip = (await db.execute(select(GeneratedClip).where(GeneratedClip.id == exp.clip_id))).scalar_one()
    acct = (
        await db.execute(
            select(SocialAccount).where(
                SocialAccount.id == payload.social_account_id, SocialAccount.organization_id == ctx.org_id
            )
        )
    ).scalar_one_or_none()
    if acct is None or acct.status != "active":
        raise api_error(status.HTTP_409_CONFLICT, "account_not_active", "Social account is inactive or missing.", req_id)

    # Hard Gate Verification (mirrors PostgreSQL trg_publish_gate)
    appr = (
        await db.execute(
            select(Approval).where(
                Approval.id == payload.approval_id,
                Approval.clip_id == clip.id,
                Approval.actor_type == "human",
                Approval.decision == "approved",
                Approval.stage == "publish",
                Approval.revoked_at.is_(None),
                Approval.content_hash == payload.content_hash,
                Approval.content_hash == (clip.content_hash or ""),
                Approval.social_account_id == acct.id,
                Approval.destination_platform == acct.platform,
            )
        )
    ).scalar_one_or_none()
    if appr is None:
        raise api_error(
            status.HTTP_403_FORBIDDEN,
            "approval_required",
            "Publishing blocked: valid human publish-stage approval bound to current content_hash and destination is required.",
            req_id,
        )

    job = PublishJob(
        organization_id=ctx.org_id,
        export_id=exp.id,
        social_account_id=acct.id,
        approval_id=appr.id,
        title=payload.title,
        description=payload.description,
        hashtags=payload.hashtags,
        visibility="private" if acct.app_review_state == "unaudited_private_only" else payload.visibility,
        scheduled_at=payload.scheduled_at,
        status="scheduled" if payload.scheduled_at else "pending",
        created_by=ctx.user_id,
    )
    db.add(job)
    await db.flush()

    adapter = SandboxedStubPublisherAdapter(acct.platform)
    res = await adapter.publish(job=job, account=acct, export=exp)
    job.attempt = 1
    job.status = res["status"]
    job.error_code = res.get("error_code")
    job.error_message = res.get("error_message")

    db.add(
        PublishingAttempt(
            organization_id=ctx.org_id,
            publish_job_id=job.id,
            attempt_number=1,
            status="succeeded" if res["status"] == "published" else "rejected",
            error_code=res.get("error_code"),
            error_message=res.get("error_message"),
            duration_ms=50,
        )
    )
    if res["status"] == "published":
        db.add(
            PublishedPost(
                publish_job_id=job.id,
                social_account_id=acct.id,
                external_post_id=res["external_post_id"],
                url=res.get("url"),
                published_at=datetime.now(UTC),
            )
        )

    await record_audit(
        db,
        action="publish.create",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="publish_job",
        entity_id=job.id,
        metadata={"status": job.status, "platform": acct.platform},
    )
    await db.commit()
    return {"id": job.id, "status": job.status, "error_code": job.error_code, "error_message": job.error_message}


@router.get("/publish-jobs")
async def list_publish_jobs(
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    rows = (
        await db.execute(select(PublishJob).where(PublishJob.organization_id == ctx.org_id).order_by(PublishJob.created_at.desc()))
    ).scalars().all()
    return {
        "items": [
            {
                "id": j.id,
                "export_id": j.export_id,
                "social_account_id": j.social_account_id,
                "approval_id": j.approval_id,
                "title": j.title,
                "status": j.status,
                "error_code": j.error_code,
                "error_message": j.error_message,
                "created_at": j.created_at,
            }
            for j in rows
        ]
    }


@router.post("/publish-jobs/{job_id}/cancel")
async def cancel_publish_job(
    job_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_human_actor("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    job = (
        await db.execute(select(PublishJob).where(PublishJob.id == job_id, PublishJob.organization_id == ctx.org_id))
    ).scalar_one_or_none()
    if job is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Publish job not found.", req_id)
    if job.status in {"pending", "scheduled", "paused"}:
        job.status = "cancelled"
        await db.commit()
    return {"id": job.id, "status": job.status}


@router.get("/published-posts")
async def list_published_posts(
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(PublishedPost)
            .join(SocialAccount, SocialAccount.id == PublishedPost.social_account_id)
            .where(SocialAccount.organization_id == ctx.org_id)
        )
    ).scalars().all()
    return {
        "items": [
            {
                "id": p.id,
                "external_post_id": p.external_post_id,
                "url": p.url,
                "published_at": p.published_at,
            }
            for p in rows
        ]
    }
