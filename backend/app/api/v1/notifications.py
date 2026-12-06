"""Notification and SSE event stream endpoints."""

import asyncio
from datetime import UTC, datetime
import json
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import AuthContext, get_auth_context
from app.db.session import get_db
from app.models.core import Notification

router = APIRouter(tags=["notifications"])


@router.get("/notifications")
async def list_notifications(
    ctx: Annotated[AuthContext, Depends(get_auth_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
    unread: bool = False,
) -> dict:
    stmt = select(Notification).where(Notification.user_id == ctx.user_id)
    if unread:
        stmt = stmt.where(Notification.read_at.is_(None))
    rows = (await db.execute(stmt.order_by(Notification.created_at.desc()).limit(50))).scalars().all()
    unread_count = (
        await db.execute(
            select(func.count(Notification.id)).where(
                Notification.user_id == ctx.user_id, Notification.read_at.is_(None)
            )
        )
    ).scalar_one()
    return {
        "items": [
            {
                "id": r.id,
                "type": r.type,
                "title": r.title,
                "body": r.body,
                "link": r.link,
                "read_at": r.read_at.isoformat() if r.read_at else None,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
        "unread_count": unread_count,
    }


@router.post("/notifications/{notif_id}/read")
async def mark_read(
    notif_id: str,
    ctx: Annotated[AuthContext, Depends(get_auth_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, bool]:
    row = (
        await db.execute(
            select(Notification).where(Notification.id == notif_id, Notification.user_id == ctx.user_id)
        )
    ).scalar_one_or_none()
    if row and row.read_at is None:
        row.read_at = datetime.now(UTC)
        await db.commit()
    return {"read": True}


@router.post("/notifications/read-all")
async def mark_all_read(
    ctx: Annotated[AuthContext, Depends(get_auth_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, bool]:
    rows = (
        await db.execute(
            select(Notification).where(Notification.user_id == ctx.user_id, Notification.read_at.is_(None))
        )
    ).scalars().all()
    now = datetime.now(UTC)
    for r in rows:
        r.read_at = now
    await db.commit()
    return {"read_all": True}


@router.get("/events")
async def sse_events(
    request: Request,
    ctx: Annotated[AuthContext, Depends(get_auth_context)],
) -> StreamingResponse:
    """Server-Sent Events endpoint emitting keepalive and workflow/job status pings."""

    async def _stream():
        yield f"event: connected\ndata: {json.dumps({'org_id': ctx.org_id, 'user_id': ctx.user_id})}\n\n"
        for _ in range(3):
            if await request.is_disconnected():
                break
            await asyncio.sleep(1.0)
            yield f"event: heartbeat\ndata: {json.dumps({'ts': datetime.now(UTC).isoformat()})}\n\n"

    return StreamingResponse(_stream(), media_type="text/event-stream")
