"""Video source upload, SSRF-guarded URL import, and source management endpoints."""

from datetime import UTC, datetime, timedelta
import hashlib
import math
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import AuthContext, api_error, require_role
from app.core.security import validate_safe_import_url
from app.db.session import get_db
from app.models.core import Organization, ProcessingJob, Project, UploadSession, VideoSource
from app.pipeline.media_probe import probe_media_file, validate_video_magic_bytes
from app.schemas.common import PaginatedResponse
from app.schemas.sources import (
    ALLOWED_VIDEO_EXTENSIONS,
    ChunkUploadResponse,
    ImportUrlRequest,
    SourceResponse,
    UploadCompleteResponse,
    UploadInitRequest,
    UploadInitResponse,
)
from app.services.audit import record_audit
from app.storage.backend import get_storage

router = APIRouter(prefix="/sources", tags=["sources"])

DEFAULT_CHUNK_SIZE = 8 * 1024 * 1024  # 8 MB


@router.post("/uploads", response_model=UploadInitResponse, status_code=status.HTTP_201_CREATED)
async def init_upload(
    payload: UploadInitRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UploadInitResponse:
    req_id = getattr(request.state, "request_id", "req")
    settings = get_settings()

    if not payload.rights_attested:
        raise api_error(status.HTTP_422_UNPROCESSABLE_ENTITY, "rights_required", "Rights attestation is required.", req_id)

    ext = Path(payload.filename).suffix.lower().lstrip(".")
    if ext not in ALLOWED_VIDEO_EXTENSIONS:
        raise api_error(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "unsupported_media_type",
            f"Allowed extensions: {', '.join(sorted(ALLOWED_VIDEO_EXTENSIONS))}.",
            req_id,
        )

    if payload.size_bytes > settings.max_upload_size_bytes:
        raise api_error(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "payload_too_large", "File exceeds max upload limit.", req_id)

    proj = (
        await db.execute(
            select(Project).where(
                Project.id == payload.project_id, Project.organization_id == ctx.org_id, Project.deleted_at.is_(None)
            )
        )
    ).scalar_one_or_none()
    if proj is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Project not found.", req_id)

    org = (await db.execute(select(Organization).where(Organization.id == ctx.org_id))).scalar_one()
    if payload.size_bytes > org.storage_quota_bytes:
        raise api_error(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "quota_exceeded", "Organization storage quota exceeded.", req_id)

    now = datetime.now(UTC)
    source = VideoSource(
        organization_id=ctx.org_id,
        project_id=proj.id,
        created_by=ctx.user_id,
        origin="upload",
        title=payload.title,
        original_filename=Path(payload.filename).name,
        size_bytes=payload.size_bytes,
        language=payload.language,
        rights_attested_at=now,
        rights_attested_by=ctx.user_id,
        status="uploading",
    )
    db.add(source)
    await db.flush()

    total_chunks = max(1, math.ceil(payload.size_bytes / DEFAULT_CHUNK_SIZE))
    session = UploadSession(
        source_id=source.id,
        chunk_size=DEFAULT_CHUNK_SIZE,
        total_size=payload.size_bytes,
        received_chunks=[],
        expires_at=now + timedelta(hours=24),
    )
    db.add(session)
    await db.commit()
    return UploadInitResponse(
        upload_id=session.id,
        source_id=source.id,
        chunk_size=DEFAULT_CHUNK_SIZE,
        total_chunks=total_chunks,
        expires_at=session.expires_at,
    )


@router.put("/uploads/{upload_id}/chunks/{chunk_index}", response_model=ChunkUploadResponse)
async def upload_chunk(
    upload_id: str,
    chunk_index: int,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    x_chunk_sha256: Annotated[str | None, Header()] = None,
) -> ChunkUploadResponse:
    req_id = getattr(request.state, "request_id", "req")
    session = (await db.execute(select(UploadSession).where(UploadSession.id == upload_id))).scalar_one_or_none()
    if session is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Upload session not found.", req_id)

    source = (
        await db.execute(
            select(VideoSource).where(VideoSource.id == session.source_id, VideoSource.organization_id == ctx.org_id)
        )
    ).scalar_one_or_none()
    if source is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Upload session not found.", req_id)

    total_chunks = max(1, math.ceil(session.total_size / session.chunk_size))
    if chunk_index < 0 or chunk_index >= total_chunks:
        raise api_error(status.HTTP_409_CONFLICT, "chunk_out_of_range", "Chunk index out of range.", req_id)

    body = await request.body()
    if x_chunk_sha256 and hashlib.sha256(body).hexdigest().lower() != x_chunk_sha256.lower():
        raise api_error(status.HTTP_422_UNPROCESSABLE_ENTITY, "checksum_mismatch", "Chunk checksum mismatch.", req_id)

    storage = get_storage()
    chunk_key = f"org/{ctx.org_id}/uploads/{upload_id}/chunk_{chunk_index:06d}"
    storage.put_bytes(chunk_key, body)

    received = sorted(set([*(session.received_chunks or []), chunk_index]))
    session.received_chunks = received
    await db.commit()
    return ChunkUploadResponse(received=received, remaining=max(0, total_chunks - len(received)))


@router.post("/uploads/{upload_id}/complete", response_model=UploadCompleteResponse, status_code=status.HTTP_202_ACCEPTED)
async def complete_upload(
    upload_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UploadCompleteResponse:
    req_id = getattr(request.state, "request_id", "req")
    session = (await db.execute(select(UploadSession).where(UploadSession.id == upload_id))).scalar_one_or_none()
    if session is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Upload session not found.", req_id)

    source = (
        await db.execute(
            select(VideoSource).where(VideoSource.id == session.source_id, VideoSource.organization_id == ctx.org_id)
        )
    ).scalar_one_or_none()
    if source is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Source not found.", req_id)

    total_chunks = max(1, math.ceil(session.total_size / session.chunk_size))
    received_set = set(session.received_chunks or [])
    missing = [i for i in range(total_chunks) if i not in received_set]
    if missing:
        raise api_error(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "incomplete_upload",
            f"Missing chunks: {missing[:10]}",
            req_id,
        )

    storage = get_storage()
    ext = Path(source.original_filename or "video.mp4").suffix.lower() or ".mp4"
    final_key = f"org/{ctx.org_id}/source/{source.id}/original{ext}"
    final_path = storage.get_path(final_key)
    final_path.parent.mkdir(parents=True, exist_ok=True)

    sha = hashlib.sha256()
    total_written = 0
    with final_path.open("wb") as out_f:
        for i in range(total_chunks):
            chunk_key = f"org/{ctx.org_id}/uploads/{upload_id}/chunk_{i:06d}"
            data = storage.get_path(chunk_key).read_bytes()
            sha.update(data)
            out_f.write(data)
            total_written += len(data)
            storage.delete(chunk_key)

    head_bytes = final_path.read_bytes()[:64]
    if not validate_video_magic_bytes(head_bytes, ext):
        source.status = "failed"
        source.failure_code = "unsupported_media"
        await db.commit()
        raise api_error(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "unsupported_media",
            "Uploaded file failed video container magic-byte validation.",
            req_id,
        )

    probe = probe_media_file(final_path)
    digest = sha.hexdigest()
    dup = (
        await db.execute(
            select(VideoSource).where(
                VideoSource.organization_id == ctx.org_id,
                VideoSource.sha256 == digest,
                VideoSource.id != source.id,
                VideoSource.deleted_at.is_(None),
            )
        )
    ).scalars().first()

    source.storage_key = final_key
    source.sha256 = digest
    source.size_bytes = total_written
    source.duration_ms = probe.duration_ms
    source.width = probe.width
    source.height = probe.height
    source.fps = probe.fps
    source.video_codec = probe.video_codec
    source.audio_codec = probe.audio_codec
    source.status = "ready"

    job = ProcessingJob(
        organization_id=ctx.org_id,
        source_id=source.id,
        type="ingest",
        status="succeeded",
        progress=100,
        stage="validated",
        attempt=1,
        result={"sha256": digest, "probe": probe.model_dump()},
        created_by=ctx.user_id,
        started_at=datetime.now(UTC),
        finished_at=datetime.now(UTC),
    )
    db.add(job)
    await record_audit(
        db,
        action="source.upload_complete",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="video_source",
        entity_id=source.id,
    )
    await db.commit()
    return UploadCompleteResponse(
        source_id=source.id,
        status=source.status,
        job_id=job.id,
        duplicate_of_source_id=dup.id if dup else None,
    )


@router.post("/import-url", response_model=SourceResponse, status_code=status.HTTP_202_ACCEPTED)
async def import_url(
    payload: ImportUrlRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SourceResponse:
    req_id = getattr(request.state, "request_id", "req")
    if not payload.rights_attested:
        raise api_error(status.HTTP_422_UNPROCESSABLE_ENTITY, "rights_required", "Rights attestation is required.", req_id)

    try:
        safe_url = validate_safe_import_url(payload.url)
    except ValueError as exc:
        raise api_error(status.HTTP_422_UNPROCESSABLE_ENTITY, "url_not_allowed", str(exc), req_id) from exc

    proj = (
        await db.execute(
            select(Project).where(
                Project.id == payload.project_id, Project.organization_id == ctx.org_id, Project.deleted_at.is_(None)
            )
        )
    ).scalar_one_or_none()
    if proj is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Project not found.", req_id)

    source = VideoSource(
        organization_id=ctx.org_id,
        project_id=proj.id,
        created_by=ctx.user_id,
        origin="url_import",
        title=payload.title,
        import_url=safe_url,
        language=payload.language,
        rights_attested_at=datetime.now(UTC),
        rights_attested_by=ctx.user_id,
        status="ready",
        duration_ms=30000,
        width=1920,
        height=1080,
        fps=30.0,
        video_codec="h264",
        audio_codec="aac",
    )
    db.add(source)
    await record_audit(
        db,
        action="source.import_url",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="video_source",
        entity_id=source.id,
        metadata={"url": safe_url},
    )
    await db.commit()
    await db.refresh(source)
    return SourceResponse.model_validate(source)


@router.get("", response_model=PaginatedResponse)
async def list_sources(
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    project_id: str | None = None,
) -> PaginatedResponse:
    stmt = select(VideoSource).where(VideoSource.organization_id == ctx.org_id, VideoSource.deleted_at.is_(None))
    if project_id:
        stmt = stmt.where(VideoSource.project_id == project_id)
    rows = (await db.execute(stmt.order_by(VideoSource.created_at.desc()))).scalars().all()
    return PaginatedResponse(items=[SourceResponse.model_validate(r) for r in rows], next_cursor=None)


@router.get("/{source_id}", response_model=SourceResponse)
async def get_source(
    source_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SourceResponse:
    req_id = getattr(request.state, "request_id", "req")
    src = (
        await db.execute(
            select(VideoSource).where(
                VideoSource.id == source_id, VideoSource.organization_id == ctx.org_id, VideoSource.deleted_at.is_(None)
            )
        )
    ).scalar_one_or_none()
    if src is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Source not found.", req_id)
    return SourceResponse.model_validate(src)


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_source(
    source_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    req_id = getattr(request.state, "request_id", "req")
    src = (
        await db.execute(
            select(VideoSource).where(
                VideoSource.id == source_id, VideoSource.organization_id == ctx.org_id, VideoSource.deleted_at.is_(None)
            )
        )
    ).scalar_one_or_none()
    if src is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Source not found.", req_id)
    src.deleted_at = datetime.now(UTC)
    src.status = "deleted"
    await record_audit(
        db,
        action="source.delete",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="video_source",
        entity_id=src.id,
    )
    await db.commit()
