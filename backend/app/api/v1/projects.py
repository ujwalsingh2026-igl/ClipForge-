"""Project management endpoints (/projects)."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import AuthContext, api_error, require_role
from app.db.session import get_db
from app.models.core import Project
from app.schemas.common import PaginatedResponse
from app.schemas.projects import ProjectCreate, ProjectResponse, ProjectUpdate
from app.services.audit import record_audit

router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("", response_model=PaginatedResponse)
async def list_projects(
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PaginatedResponse:
    rows = (
        await db.execute(
            select(Project)
            .where(Project.organization_id == ctx.org_id, Project.deleted_at.is_(None))
            .order_by(Project.created_at.desc())
        )
    ).scalars().all()
    return PaginatedResponse(items=[ProjectResponse.model_validate(r) for r in rows], next_cursor=None)


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    payload: ProjectCreate,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ProjectResponse:
    proj = Project(
        organization_id=ctx.org_id,
        name=payload.name,
        description=payload.description,
        default_template_id=payload.default_template_id,
        settings=payload.settings,
        created_by=ctx.user_id,
    )
    db.add(proj)
    await db.flush()
    await record_audit(
        db,
        action="project.create",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="project",
        entity_id=proj.id,
    )
    await db.commit()
    await db.refresh(proj)
    return ProjectResponse.model_validate(proj)


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("viewer"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ProjectResponse:
    req_id = getattr(request.state, "request_id", "req")
    proj = (
        await db.execute(
            select(Project).where(
                Project.id == project_id, Project.organization_id == ctx.org_id, Project.deleted_at.is_(None)
            )
        )
    ).scalar_one_or_none()
    if proj is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Project not found.", req_id)
    return ProjectResponse.model_validate(proj)


@router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: str,
    payload: ProjectUpdate,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("editor"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ProjectResponse:
    req_id = getattr(request.state, "request_id", "req")
    proj = (
        await db.execute(
            select(Project).where(
                Project.id == project_id, Project.organization_id == ctx.org_id, Project.deleted_at.is_(None)
            )
        )
    ).scalar_one_or_none()
    if proj is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Project not found.", req_id)
    for field in ("name", "description", "default_template_id", "settings"):
        val = getattr(payload, field)
        if val is not None:
            setattr(proj, field, val)
    await db.commit()
    await db.refresh(proj)
    return ProjectResponse.model_validate(proj)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: str,
    request: Request,
    ctx: Annotated[AuthContext, Depends(require_role("admin"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    req_id = getattr(request.state, "request_id", "req")
    proj = (
        await db.execute(
            select(Project).where(
                Project.id == project_id, Project.organization_id == ctx.org_id, Project.deleted_at.is_(None)
            )
        )
    ).scalar_one_or_none()
    if proj is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "not_found", "Project not found.", req_id)
    proj.deleted_at = datetime.now(UTC)
    await record_audit(
        db,
        action="project.delete",
        organization_id=ctx.org_id,
        actor_user_id=ctx.user_id,
        entity_type="project",
        entity_id=proj.id,
    )
    await db.commit()
