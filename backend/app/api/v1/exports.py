"""Export profiles, validated ZIP/metadata export generation, and download endpoints."""

from datetime import UTC, datetime, timedelta
import io
import json
from typing import Annotated, Any
import zipfile

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import FileResponse
from pydantic import Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import AuthContext, api_error, require_role
from app.db.session import get_db
from app.models.core import Approval, Export, ExportProfile, GeneratedClip
from app.schemas.common import StrictSchema
from app.services.audit import record_audit
from app.storage.backend import get_storage

router = APIRouter(tags=["exports"])


class CreateExportRequest(StrictSchema):
    clip_ids: list[str] = Field(min_length=1, max_length=25)
    profiles: list[str] = Field(min_length=1, max_length=5)
    include_metadata: bool = True


@router.get("/export-profiles")
async def list_export_profiles(
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(ExportProfile).where(
                or_(ExportProfile.organization_id.is_(None), ExportProfile.organization_id == ctx.org_id)
            )
        )
    ).scalars().all()
    return {
        "items": [
            {
                "id": p.id,
                "key": p.key,
                "platform": p.platform,
                "width": p.width,
                "height": p.height,
                "fps": p.fps,
                "max_duration_s": p.max_duration_s,
                "min_duration_s": p.min_duration_s,
                "safe_area": p.safe_area,
                "metadata_limits": p.metadata_limits,
                "verified_at": p.verified_at.isoformat() if p.verified_at else None,
            }
            for p in rows
        ]
    }


@router.post("/exports", status_code=status.HTTP_202_ACCEPTED)
async def create_exports(
    payload: CreateExportRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    profiles = (
        await db.execute(
            select(ExportProfile).where(
                ExportProfile.key.in_(payload.profiles),
                or_(ExportProfile.organization_id.is_(None), ExportProfile.organization_id == ctx.org_id),
            )
        )
    ).scalars().all()
    profile_map = {p.key: p for p in profiles}
    if len(profile_map) != len(set(payload.profiles)):
        raise api_error(status.HTTP_422_UNPROCESSABLE_ENTITY, "invalid_profile", "One or more export profiles not found.", req_id)

    storage = get_storage()
    created_exports: list[dict[str, Any]] = []

    for cid in payload.clip_ids:
        clip = (
            await db.execute(
                select(GeneratedClip).where(
                    GeneratedClip.id == cid, GeneratedClip.organization_id == ctx.org_id, GeneratedClip.deleted_at.is_(None)
                )
            )
        ).scalar_one_or_none()
        if clip is None:
            raise api_error(status.HTTP_404_NOT_FOUND, "not_found", f"Clip {cid} not found.", req_id)

        # Require valid non-revoked human approval for current content_hash
        appr = (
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
        if appr is None:
            raise api_error(
                status.HTTP_409_CONFLICT,
                "approval_required",
                f"Clip {cid} requires current human approval before export.",
                req_id,
            )

        dur_s = (clip.duration_ms or (clip.end_ms - clip.start_ms)) / 1000.0
        for p_key in payload.profiles:
            prof = profile_map[p_key]
            if dur_s > prof.max_duration_s or dur_s < prof.min_duration_s:
                raise api_error(
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                    "profile_duration_violation",
                    f"Clip duration {dur_s:.1f}s violates {prof.key} range [{prof.min_duration_s}s..{prof.max_duration_s}s].",
                    req_id,
                )

            exp = Export(
                organization_id=ctx.org_id,
                clip_id=clip.id,
                profile_id=prof.id,
                approval_id=appr.id,
                duration_ms=int(dur_s * 1000),
                status="rendering",
            )
            db.add(exp)
            await db.flush()

            # Package clip MP4 + platform metadata JSON into downloadable ZIP
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                if clip.storage_key and storage.exists(clip.storage_key):
                    zf.write(storage.get_path(clip.storage_key), arcname=f"{prof.key}_{clip.id}.mp4")
                if payload.include_metadata:
                    meta = {
                        "clip_id": clip.id,
                        "version": clip.version,
                        "content_hash": clip.content_hash,
                        "platform": prof.platform,
                        "profile": prof.key,
                        "title": clip.title,
                        "description": clip.description,
                        "hashtags": clip.hashtags,
                        "approval_id": appr.id,
                    }
                    zf.writestr("metadata.json", json.dumps(meta, indent=2))

            zip_bytes = buf.getvalue()
            exp_key = f"org/{ctx.org_id}/exports/{exp.id}/{prof.key}.zip"
            storage.put_bytes(exp_key, zip_bytes)
            exp.storage_key = exp_key
            exp.size_bytes = len(zip_bytes)
            exp.status = "ready"
            exp.expires_at = datetime.now(UTC) + timedelta(days=7)
            created_exports.append({"id": exp.id, "clip_id": clip.id, "profile": prof.key, "status": exp.status})

    await record_audit(
        db,
        action="export.create",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="export",
        entity_id=created_exports[0]["id"] if created_exports else None,
        metadata={"count": len(created_exports)},
    )
    await db.commit()
    return {"exports": created_exports}


@router.get("/exports")
async def list_exports(
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    rows = (
        await db.execute(select(Export).where(Export.organization_id == ctx.org_id).order_by(Export.created_at.desc()).limit(50))
    ).scalars().all()
    return {
        "items": [
            {
                "id": e.id,
                "clip_id": e.clip_id,
                "profile_id": e.profile_id,
                "approval_id": e.approval_id,
                "size_bytes": e.size_bytes,
                "duration_ms": e.duration_ms,
                "status": e.status,
                "expires_at": e.expires_at,
                "created_at": e.created_at,
            }
            for e in rows
        ]
    }


@router.get("/exports/{export_id}/download")
async def download_export(
    export_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    req_id = getattr(request.state, "request_id", "req")
    exp = (
        await db.execute(select(Export).where(Export.id == export_id, Export.organization_id == ctx.org_id))
    ).scalar_one_or_none()
    if exp is None or not exp.storage_key:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Export not found.", req_id)
    path = get_storage().get_path(exp.storage_key)
    if not path.exists():
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Export file missing.", req_id)
    return FileResponse(path, media_type="application/zip", filename=f"clipforge_export_{exp.id}.zip")


@router.get("/exports/{export_id}/publishing-eligibility")
async def export_publishing_eligibility(
    export_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    exp = (
        await db.execute(select(Export).where(Export.id == export_id, Export.organization_id == ctx.org_id))
    ).scalar_one_or_none()
    if exp is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Export not found.", req_id)
    clip = (await db.execute(select(GeneratedClip).where(GeneratedClip.id == exp.clip_id))).scalar_one()
    pub_appr = (
        await db.execute(
            select(Approval).where(
                Approval.clip_id == clip.id,
                Approval.actor_type == "human",
                Approval.decision == "approved",
                Approval.stage == "publish",
                Approval.revoked_at.is_(None),
                Approval.content_hash == (clip.content_hash or ""),
            )
        )
    ).scalars().first()
    return {
        "export_id": exp.id,
        "clip_id": clip.id,
        "content_hash": clip.content_hash,
        "eligible": pub_appr is not None and exp.status == "ready" and clip.status != "rejected",
        "blocking_reasons": [] if pub_appr else ["missing_human_publish_approval"],
    }
