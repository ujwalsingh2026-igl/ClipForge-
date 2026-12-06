"""Clip management, editing, revision history, quality evaluations, captions, templates & media endpoints."""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import FileResponse
from pydantic import Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import AuthContext, api_error, require_role
from app.db.session import get_db
from app.models.agentic import QualityEvaluation, RevisionHistory
from app.models.core import (
    Approval,
    Asset,
    CandidateClip,
    Caption,
    EditingTemplate,
    Effect,
    GeneratedClip,
    VideoSource,
)
from app.pipeline.captions import generate_ass_subtitles, validate_caption_words
from app.pipeline.ffmpeg_engine import render_clip_deterministic
from app.pipeline.qc import run_deterministic_qc
from app.schemas.common import StrictSchema
from app.services.audit import record_audit
from app.storage.backend import get_storage

router = APIRouter(tags=["clips"])


class ClipPatchRequest(StrictSchema):
    title: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=2200)
    hashtags: list[str] | None = None
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, gt=0)
    template_id: str | None = None


class ClipReviseRequest(StrictSchema):
    mode: str = "manual_or_agent"
    instruction: str = Field(min_length=1, max_length=500)
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, gt=0)


class CaptionsUpdateRequest(StrictSchema):
    language: str = "en"
    style: dict[str, Any] = Field(default_factory=lambda: {"preset": "karaoke_pop", "font": "Inter", "size": 64})
    words: list[dict[str, Any]]
    rerender: bool = True


async def _revoke_clip_approvals(db: AsyncSession, clip_id: str) -> int:
    """Service-layer mirror of PostgreSQL trg_clip_change_invalidates_approval."""
    rows = (
        await db.execute(select(Approval).where(Approval.clip_id == clip_id, Approval.revoked_at.is_(None)))
    ).scalars().all()
    now = datetime.now(UTC)
    for r in rows:
        r.revoked_at = now
    return len(rows)


async def _serialize_clip(db: AsyncSession, clip: GeneratedClip) -> dict[str, Any]:
    cand = None
    if clip.candidate_id:
        cand = (await db.execute(select(CandidateClip).where(CandidateClip.id == clip.candidate_id))).scalar_one_or_none()
    latest_appr = (
        await db.execute(
            select(Approval)
            .where(Approval.clip_id == clip.id, Approval.revoked_at.is_(None))
            .order_by(Approval.decided_at.desc())
        )
    ).scalars().first()
    latest_qc = (
        await db.execute(
            select(QualityEvaluation)
            .where(QualityEvaluation.clip_id == clip.id)
            .order_by(QualityEvaluation.created_at.desc())
        )
    ).scalars().first()

    return {
        "id": clip.id,
        "source_id": clip.source_id,
        "candidate_id": clip.candidate_id,
        "version": clip.version,
        "status": clip.status,
        "title": clip.title,
        "description": clip.description,
        "hashtags": clip.hashtags or [],
        "start_ms": clip.start_ms,
        "end_ms": clip.end_ms,
        "duration_ms": clip.duration_ms or (clip.end_ms - clip.start_ms),
        "template_id": clip.template_id,
        "heuristic_score": float(cand.heuristic_score) if cand else None,
        "confidence": float(cand.confidence) if cand else None,
        "components": cand.components if cand else None,
        "tags": cand.tags if cand else [],
        "flags": cand.flags if cand else [],
        "score_label": "Heuristic score",
        "degraded": clip.degraded,
        "content_hash": clip.content_hash,
        "render_plan": clip.render_plan,
        "approval": {
            "id": latest_appr.id,
            "decision": latest_appr.decision,
            "stage": latest_appr.stage,
            "destination_platform": latest_appr.destination_platform,
            "social_account_id": latest_appr.social_account_id,
            "decided_at": latest_appr.decided_at,
        }
        if latest_appr
        else None,
        "latest_qc": {
            "verdict": latest_qc.verdict,
            "qc_score": float(latest_qc.qc_score) if latest_qc.qc_score is not None else None,
            "defects": latest_qc.defects,
        }
        if latest_qc
        else None,
        "created_at": clip.created_at,
        "updated_at": clip.updated_at,
    }


@router.get("/clips")
async def list_clips(
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    status_filter: str | None = None,
    source_id: str | None = None,
) -> dict[str, Any]:
    stmt = select(GeneratedClip).where(GeneratedClip.organization_id == ctx.org_id, GeneratedClip.deleted_at.is_(None))
    if status_filter:
        stmt = stmt.where(GeneratedClip.status == status_filter)
    if source_id:
        stmt = stmt.where(GeneratedClip.source_id == source_id)
    rows = (await db.execute(stmt.order_by(GeneratedClip.created_at.desc()).limit(100))).scalars().all()
    items = [await _serialize_clip(db, c) for c in rows]
    return {"items": items, "next_cursor": None}


@router.get("/clips/{clip_id}")
async def get_clip(
    clip_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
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
    return await _serialize_clip(db, clip)


@router.patch("/clips/{clip_id}")
async def patch_clip(
    clip_id: str,
    payload: ClipPatchRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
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

    material_changed = False
    if payload.title is not None:
        clip.title = payload.title
    if payload.description is not None:
        clip.description = payload.description
    if payload.hashtags is not None:
        clip.hashtags = payload.hashtags
    if payload.start_ms is not None and payload.start_ms != clip.start_ms:
        clip.start_ms = payload.start_ms
        material_changed = True
    if payload.end_ms is not None and payload.end_ms != clip.end_ms:
        clip.end_ms = payload.end_ms
        material_changed = True
    if payload.template_id is not None and payload.template_id != clip.template_id:
        clip.template_id = payload.template_id
        material_changed = True

    if clip.end_ms <= clip.start_ms or (clip.end_ms - clip.start_ms) < 3000:
        raise api_error(status.HTTP_422_UNPROCESSABLE_ENTITY, "validation_error", "Clip duration must be >= 3s.", req_id)

    if material_changed:
        invalidated = await _revoke_clip_approvals(db, clip.id)
        clip.status = "ready_for_review"
        db.add(
            RevisionHistory(
                organization_id=ctx.org_id,
                clip_id=clip.id,
                from_version=clip.version,
                to_version=clip.version,
                previous_content_hash=clip.content_hash,
                new_content_hash=clip.content_hash,
                triggered_by_type="human",
                triggered_by_user_id=ctx.user_id,
                reason="Human metadata/trim edit",
                invalidated_approval_count=invalidated,
            )
        )
    await db.commit()
    await db.refresh(clip)
    data = await _serialize_clip(db, clip)
    data["render_required"] = material_changed
    return data


@router.post("/clips/{clip_id}/revise")
@router.post("/clips/{clip_id}/render")
async def revise_or_render_clip(
    clip_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    payload: ClipReviseRequest | None = None,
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

    src = (await db.execute(select(VideoSource).where(VideoSource.id == clip.source_id))).scalar_one()
    prev_ver = clip.version
    prev_hash = clip.content_hash
    new_ver = prev_ver + 1

    if payload and payload.start_ms is not None:
        clip.start_ms = payload.start_ms
    if payload and payload.end_ms is not None:
        clip.end_ms = payload.end_ms

    plan = dict(clip.render_plan or {})
    plan["source"] = {"asset_key": src.storage_key or "", "in_ms": clip.start_ms, "out_ms": clip.end_ms}
    plan["deterministic_seed"] = f"{clip.id}:v{new_ver}"

    storage = get_storage()
    cap = (await db.execute(select(Caption).where(Caption.clip_id == clip.id))).scalar_one_or_none()
    ass_path = storage.get_path(cap.ass_storage_key) if cap and cap.ass_storage_key else None
    out_key = f"org/{ctx.org_id}/clips/{clip.id}/v{new_ver}.mp4"

    res = render_clip_deterministic(
        src_path=storage.get_path(src.storage_key) if src.storage_key else None,
        out_path=storage.get_path(out_key),
        thumb_path=None,
        plan=plan,
        ass_path=ass_path,
    )
    clip.version = new_ver
    clip.render_plan = plan
    clip.storage_key = out_key
    clip.content_hash = res.content_hash
    clip.duration_ms = res.duration_ms
    clip.status = "ready_for_review"
    clip.degraded = res.degraded

    invalidated = await _revoke_clip_approvals(db, clip.id)
    db.add(
        RevisionHistory(
            organization_id=ctx.org_id,
            clip_id=clip.id,
            from_version=prev_ver,
            to_version=new_ver,
            previous_content_hash=prev_hash,
            new_content_hash=res.content_hash,
            triggered_by_type="human",
            triggered_by_user_id=ctx.user_id,
            reason=payload.instruction if payload else "Manual re-render requested",
            invalidated_approval_count=invalidated,
        )
    )
    await record_audit(
        db,
        action="clip.revised",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="generated_clip",
        entity_id=clip.id,
        metadata={"new_version": new_ver, "invalidated_approvals": invalidated},
    )
    await db.commit()
    return await _serialize_clip(db, clip)


@router.get("/clips/{clip_id}/revisions")
async def get_clip_revisions(
    clip_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    clip = (
        await db.execute(select(GeneratedClip).where(GeneratedClip.id == clip_id, GeneratedClip.organization_id == ctx.org_id))
    ).scalar_one_or_none()
    if clip is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Clip not found.", req_id)
    rows = (
        await db.execute(select(RevisionHistory).where(RevisionHistory.clip_id == clip.id).order_by(RevisionHistory.to_version.desc()))
    ).scalars().all()
    return {
        "items": [
            {
                "id": r.id,
                "from_version": r.from_version,
                "to_version": r.to_version,
                "previous_content_hash": r.previous_content_hash,
                "new_content_hash": r.new_content_hash,
                "triggered_by_type": r.triggered_by_type,
                "reason": r.reason,
                "invalidated_approval_count": r.invalidated_approval_count,
                "created_at": r.created_at,
            }
            for r in rows
        ]
    }


@router.get("/clips/{clip_id}/evaluations")
async def get_clip_evaluations(
    clip_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    clip = (
        await db.execute(select(GeneratedClip).where(GeneratedClip.id == clip_id, GeneratedClip.organization_id == ctx.org_id))
    ).scalar_one_or_none()
    if clip is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Clip not found.", req_id)
    rows = (
        await db.execute(
            select(QualityEvaluation).where(QualityEvaluation.clip_id == clip.id).order_by(QualityEvaluation.created_at.desc())
        )
    ).scalars().all()
    return {
        "items": [
            {
                "id": q.id,
                "clip_version": q.clip_version,
                "verdict": q.verdict,
                "qc_score": float(q.qc_score) if q.qc_score is not None else None,
                "deterministic_checks": q.deterministic_checks,
                "defects": q.defects,
                "evaluated_by": q.evaluated_by,
                "created_at": q.created_at,
            }
            for q in rows
        ]
    }


@router.post("/clips/{clip_id}/evaluate")
async def evaluate_clip(
    clip_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    clip = (
        await db.execute(select(GeneratedClip).where(GeneratedClip.id == clip_id, GeneratedClip.organization_id == ctx.org_id))
    ).scalar_one_or_none()
    if clip is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Clip not found.", req_id)
    src = (await db.execute(select(VideoSource).where(VideoSource.id == clip.source_id))).scalar_one()
    asset_ids = (
        await db.execute(
            select(Asset.id).where(or_(Asset.organization_id.is_(None), Asset.organization_id == ctx.org_id))
        )
    ).scalars().all()
    cap = (await db.execute(select(Caption).where(Caption.clip_id == clip.id))).scalar_one_or_none()
    qc_raw = run_deterministic_qc(
        clip_path=get_storage().get_path(clip.storage_key) if clip.storage_key else None,
        expected_duration_ms=clip.duration_ms or (clip.end_ms - clip.start_ms),
        render_plan=clip.render_plan or {},
        licensed_asset_ids=set(asset_ids),
        captions_words=cap.words if cap else [],
        source_duration_ms=src.duration_ms or 30000,
    )
    ev = QualityEvaluation(
        organization_id=ctx.org_id,
        clip_id=clip.id,
        clip_version=clip.version,
        content_hash=clip.content_hash or "",
        revision_attempt=0,
        verdict="pass" if qc_raw["all_passed"] else "fail_manual_review",
        qc_score=qc_raw["deterministic_score"],
        deterministic_checks=qc_raw["checks"],
        defects=qc_raw["defects"],
        evaluated_by="deterministic_qc_endpoint",
    )
    db.add(ev)
    await db.commit()
    return {
        "evaluation_id": ev.id,
        "verdict": ev.verdict,
        "qc_score": float(ev.qc_score),
        "checks": ev.deterministic_checks,
        "defects": ev.defects,
    }


@router.get("/clips/{clip_id}/captions")
async def get_clip_captions(
    clip_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    clip = (
        await db.execute(select(GeneratedClip).where(GeneratedClip.id == clip_id, GeneratedClip.organization_id == ctx.org_id))
    ).scalar_one_or_none()
    if clip is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Clip not found.", req_id)
    cap = (await db.execute(select(Caption).where(Caption.clip_id == clip.id))).scalar_one_or_none()
    if cap is None:
        return {"clip_id": clip.id, "language": "en", "style": {}, "words": []}
    return {"id": cap.id, "clip_id": clip.id, "language": cap.language, "style": cap.style, "words": cap.words}


@router.put("/clips/{clip_id}/captions")
async def update_clip_captions(
    clip_id: str,
    payload: CaptionsUpdateRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    req_id = getattr(request.state, "request_id", "req")
    clip = (
        await db.execute(select(GeneratedClip).where(GeneratedClip.id == clip_id, GeneratedClip.organization_id == ctx.org_id))
    ).scalar_one_or_none()
    if clip is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Clip not found.", req_id)
    dur_s = max(1.0, (clip.end_ms - clip.start_ms) / 1000.0)
    try:
        warnings = validate_caption_words(payload.words, clip_duration_s=dur_s)
    except ValueError as exc:
        raise api_error(status.HTTP_422_UNPROCESSABLE_ENTITY, "validation_error", str(exc), req_id) from exc

    ass_text = generate_ass_subtitles(payload.words, style=payload.style)
    ass_key = f"org/{ctx.org_id}/clips/{clip.id}/captions_v{clip.version + 1}.ass"
    get_storage().put_bytes(ass_key, ass_text.encode("utf-8"))

    cap = (await db.execute(select(Caption).where(Caption.clip_id == clip.id))).scalar_one_or_none()
    if cap:
        cap.language = payload.language
        cap.style = payload.style
        cap.words = payload.words
        cap.ass_storage_key = ass_key
    else:
        cap = Caption(clip_id=clip.id, language=payload.language, style=payload.style, words=payload.words, ass_storage_key=ass_key)
        db.add(cap)

    await _revoke_clip_approvals(db, clip.id)
    await db.commit()
    return {"captions_id": cap.id, "warnings": warnings, "ass_storage_key": ass_key}


@router.get("/clips/{clip_id}/media")
async def stream_clip_media(
    clip_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    req_id = getattr(request.state, "request_id", "req")
    clip = (
        await db.execute(select(GeneratedClip).where(GeneratedClip.id == clip_id, GeneratedClip.organization_id == ctx.org_id))
    ).scalar_one_or_none()
    if clip is None or not clip.storage_key:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Clip media not found.", req_id)
    path = get_storage().get_path(clip.storage_key)
    if not path.exists():
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Clip media file missing.", req_id)
    return FileResponse(path, media_type="video/mp4", filename=f"clip_{clip.id}_v{clip.version}.mp4")


@router.get("/templates")
async def list_templates(
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(EditingTemplate).where(
                or_(EditingTemplate.organization_id.is_(None), EditingTemplate.organization_id == ctx.org_id),
                EditingTemplate.is_active.is_(True),
            )
        )
    ).scalars().all()
    return {"items": [{"id": t.id, "name": t.name, "version": t.version, "definition": t.definition} for t in rows]}


@router.get("/effects")
async def list_effects(
    _ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    rows = (await db.execute(select(Effect).where(Effect.is_active.is_(True)))).scalars().all()
    return {"items": [{"id": e.id, "key": e.key, "category": e.category, "name": e.name, "tier": e.tier} for e in rows]}
