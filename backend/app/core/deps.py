"""FastAPI authentication, RBAC, and human-actor enforcement dependencies."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_access_token
from app.db.session import get_db
from app.models.core import OrgMember, User

ROLE_LEVELS = {
    "viewer": 1,
    "reviewer": 2,
    "editor": 3,
    "admin": 4,
    "owner": 5,
}

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class AuthContext:
    """Verified caller identity and organization scope."""

    user_id: str
    org_id: str
    role: str
    actor_type: str  # 'human' | 'agent' | 'service'
    email: str
    display_name: str


def api_error(status_code: int, code: str, message: str, request_id: str = "req") -> HTTPException:
    """Construct a structured HTTPException matching the API error envelope."""
    return HTTPException(
        status_code=status_code,
        detail={"code": code, "message": message, "details": [], "request_id": request_id},
    )


async def get_auth_context(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AuthContext:
    """Validate Bearer JWT and resolve active user + org membership."""
    req_id = getattr(request.state, "request_id", "req")
    if creds is None or not creds.credentials:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "unauthenticated", "Authentication required.", req_id)
    try:
        payload = decode_access_token(creds.credentials)
    except jwt.PyJWTError as exc:
        raise api_error(
            status.HTTP_401_UNAUTHORIZED, "unauthenticated", "Invalid or expired access token.", req_id
        ) from exc

    user_id = str(payload.get("sub", ""))
    org_id = str(payload.get("org_id", ""))
    actor_type = str(payload.get("actor_type", "human"))

    user = (await db.execute(select(User).where(User.id == user_id, User.is_active.is_(True)))).scalar_one_or_none()
    if user is None:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "unauthenticated", "User not found or inactive.", req_id)

    member = (
        await db.execute(
            select(OrgMember).where(OrgMember.organization_id == org_id, OrgMember.user_id == user_id)
        )
    ).scalar_one_or_none()
    if member is None:
        raise api_error(status.HTTP_403_FORBIDDEN, "forbidden", "Organization membership invalid.", req_id)

    return AuthContext(
        user_id=user.id,
        org_id=org_id,
        role=member.role,
        actor_type=actor_type,
        email=user.email,
        display_name=user.display_name,
    )


def require_role(min_role: str):
    """Dependency enforcing minimum RBAC role level."""
    min_level = ROLE_LEVELS[min_role]

    async def _checker(
        request: Request,
        ctx: Annotated[AuthContext, Depends(get_auth_context)],
    ) -> AuthContext:
        if ROLE_LEVELS.get(ctx.role, 0) < min_level:
            req_id = getattr(request.state, "request_id", "req")
            raise api_error(
                status.HTTP_403_FORBIDDEN,
                "forbidden",
                f"Role '{min_role}' or higher is required.",
                req_id,
            )
        return ctx

    return _checker


def require_human_actor(min_role: str = "reviewer"):
    """Non-negotiable guard rejecting any agent or service token from approval/publish gates."""
    min_level = ROLE_LEVELS[min_role]

    async def _checker(
        request: Request,
        ctx: Annotated[AuthContext, Depends(get_auth_context)],
    ) -> AuthContext:
        req_id = getattr(request.state, "request_id", "req")
        if ctx.actor_type != "human":
            raise api_error(
                status.HTTP_403_FORBIDDEN,
                "agent_approval_forbidden",
                "Only verified human actors may approve, reject, or initiate publishing.",
                req_id,
            )
        if ROLE_LEVELS.get(ctx.role, 0) < min_level:
            raise api_error(
                status.HTTP_403_FORBIDDEN,
                "forbidden",
                f"Role '{min_role}' or higher is required.",
                req_id,
            )
        return ctx

    return _checker
