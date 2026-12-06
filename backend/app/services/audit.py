"""Audit log and notification service helpers."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.core import AuditLog, Notification


async def record_audit(
    db: AsyncSession,
    *,
    action: str,
    organization_id: str | None = None,
    actor_user_id: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    ip: str | None = None,
    user_agent: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditLog:
    """Append an immutable audit log entry."""
    entry = AuditLog(
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        ip=ip,
        user_agent=user_agent,
        metadata_json=metadata or {},
    )
    db.add(entry)
    return entry


async def create_notification(
    db: AsyncSession,
    *,
    user_id: str,
    organization_id: str | None,
    notif_type: str,
    title: str,
    body: str | None = None,
    link: str | None = None,
) -> Notification:
    """Create an in-app user notification."""
    notif = Notification(
        user_id=user_id,
        organization_id=organization_id,
        type=notif_type,
        title=title,
        body=body,
        link=link,
    )
    db.add(notif)
    return notif
