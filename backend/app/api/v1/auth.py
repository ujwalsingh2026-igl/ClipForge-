"""Authentication and profile endpoints (/auth/*, /me)."""

from datetime import UTC, datetime, timedelta
import secrets
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import AuthContext, api_error, get_auth_context
from app.core.security import (
    create_access_token,
    hash_password,
    hash_token,
    is_password_breached,
    verify_password,
)
from app.db.session import get_db
from app.models.core import Organization, OrgMember, Project, RefreshToken, User, new_uuid
from app.schemas.auth import (
    LoginRequest,
    LoginResponse,
    MeResponse,
    PasswordChangeRequest,
    ProfileUpdateRequest,
    RegisterRequest,
    RegisterResponse,
    UserSummary,
)
from app.services.audit import record_audit

router = APIRouter(tags=["auth"])


@router.post("/auth/register", response_model=RegisterResponse, status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> RegisterResponse:
    req_id = getattr(request.state, "request_id", "req")
    if not payload.accept_terms:
        raise api_error(status.HTTP_422_UNPROCESSABLE_ENTITY, "validation_error", "Terms must be accepted.", req_id)
    if is_password_breached(payload.password):
        raise api_error(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "validation_error",
            "Password appears in common breached password lists.",
            req_id,
        )

    existing = (await db.execute(select(User).where(User.email == payload.email.lower()))).scalar_one_or_none()
    if existing is not None:
        raise api_error(status.HTTP_409_CONFLICT, "email_in_use", "Unable to register with this email.", req_id)

    user = User(
        email=payload.email.lower(),
        password_hash=hash_password(payload.password),
        display_name=payload.display_name,
        email_verified_at=datetime.now(UTC),  # Auto-verified in local pilot; email token flow supported
    )
    org = Organization(
        name=f"{payload.display_name}'s Workspace",
        settings={
            "allow_cloud_ai": True,
            "cloud_ai_data_policy": "no_training_only",
            "max_job_budget_usd": get_settings().default_job_max_cost_usd,
            "monthly_ai_budget_usd": 10.0,
        },
    )
    db.add_all([user, org])
    await db.flush()

    member = OrgMember(organization_id=org.id, user_id=user.id, role="owner")
    default_project = Project(
        organization_id=org.id,
        name="My First Project",
        description="Default autonomous clip production workspace",
        created_by=user.id,
    )
    db.add_all([member, default_project])
    await record_audit(
        db,
        action="auth.register",
        organization_id=org.id,
        actor_user_id=user.id,
        entity_type="user",
        entity_id=user.id,
        ip=request.client.host if request.client else None,
    )
    await db.commit()
    return RegisterResponse(id=user.id, email=user.email, verification_sent=True)


@router.post("/auth/login", response_model=LoginResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> LoginResponse:
    req_id = getattr(request.state, "request_id", "req")
    settings = get_settings()
    user = (await db.execute(select(User).where(User.email == payload.email.lower()))).scalar_one_or_none()
    if user is None:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "invalid_credentials", "Email or password incorrect.", req_id)

    now = datetime.now(UTC)
    if user.locked_until is not None and user.locked_until.replace(tzinfo=UTC) > now:
        raise api_error(status.HTTP_423_LOCKED, "account_locked", "Account temporarily locked due to failed attempts.", req_id)

    if not verify_password(payload.password, user.password_hash):
        user.failed_login_count += 1
        if user.failed_login_count >= 5:
            user.locked_until = now + timedelta(minutes=10)
        await record_audit(
            db,
            action="auth.login_failed",
            actor_user_id=user.id,
            entity_type="user",
            entity_id=user.id,
            ip=request.client.host if request.client else None,
        )
        await db.commit()
        raise api_error(status.HTTP_401_UNAUTHORIZED, "invalid_credentials", "Email or password incorrect.", req_id)

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now

    member = (await db.execute(select(OrgMember).where(OrgMember.user_id == user.id))).scalars().first()
    if member is None:
        raise api_error(status.HTTP_403_FORBIDDEN, "forbidden", "User has no organization membership.", req_id)

    raw_refresh = secrets.token_urlsafe(48)
    refresh_row = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(raw_refresh),
        family_id=new_uuid(),
        expires_at=now + timedelta(days=settings.refresh_token_expire_days),
        user_agent=request.headers.get("user-agent"),
        ip=request.client.host if request.client else None,
    )
    db.add(refresh_row)
    await record_audit(
        db,
        action="auth.login",
        organization_id=member.organization_id,
        actor_user_id=user.id,
        entity_type="user",
        entity_id=user.id,
        ip=request.client.host if request.client else None,
    )
    await db.commit()

    access_token = create_access_token(
        user_id=user.id,
        org_id=member.organization_id,
        role=member.role,
        actor_type="human",
    )
    response.set_cookie(
        key="cf_refresh",
        value=raw_refresh,
        httponly=True,
        samesite="lax",
        secure=settings.app_env == "production",
        max_age=settings.refresh_token_expire_days * 86400,
    )
    return LoginResponse(
        access_token=access_token,
        expires_in=settings.access_token_expire_minutes * 60,
        user=UserSummary(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            org_id=member.organization_id,
            role=member.role,
        ),
    )


@router.post("/auth/refresh", response_model=LoginResponse)
async def refresh_token_endpoint(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    cf_refresh: Annotated[str | None, Cookie()] = None,
) -> LoginResponse:
    req_id = getattr(request.state, "request_id", "req")
    settings = get_settings()
    if not cf_refresh:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "unauthenticated", "Refresh cookie missing.", req_id)

    token_row = (
        await db.execute(select(RefreshToken).where(RefreshToken.token_hash == hash_token(cf_refresh)))
    ).scalar_one_or_none()
    now = datetime.now(UTC)
    if token_row is None:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "unauthenticated", "Invalid refresh token.", req_id)

    if token_row.revoked_at is not None:
        # Reuse detection: revoke entire family
        family_tokens = (
            await db.execute(select(RefreshToken).where(RefreshToken.family_id == token_row.family_id))
        ).scalars().all()
        for t in family_tokens:
            t.revoked_at = now
        await db.commit()
        raise api_error(status.HTTP_401_UNAUTHORIZED, "token_reused", "Refresh token reuse detected.", req_id)

    if token_row.expires_at.replace(tzinfo=UTC) <= now:
        raise api_error(status.HTTP_401_UNAUTHORIZED, "unauthenticated", "Refresh token expired.", req_id)

    token_row.revoked_at = now
    new_raw = secrets.token_urlsafe(48)
    db.add(
        RefreshToken(
            user_id=token_row.user_id,
            token_hash=hash_token(new_raw),
            family_id=token_row.family_id,
            expires_at=now + timedelta(days=settings.refresh_token_expire_days),
            user_agent=request.headers.get("user-agent"),
            ip=request.client.host if request.client else None,
        )
    )
    user = (await db.execute(select(User).where(User.id == token_row.user_id))).scalar_one()
    member = (await db.execute(select(OrgMember).where(OrgMember.user_id == user.id))).scalars().first()
    await db.commit()

    access_token = create_access_token(
        user_id=user.id,
        org_id=member.organization_id,
        role=member.role,
        actor_type="human",
    )
    response.set_cookie(
        key="cf_refresh",
        value=new_raw,
        httponly=True,
        samesite="lax",
        secure=settings.app_env == "production",
        max_age=settings.refresh_token_expire_days * 86400,
    )
    return LoginResponse(
        access_token=access_token,
        expires_in=settings.access_token_expire_minutes * 60,
        user=UserSummary(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            org_id=member.organization_id,
            role=member.role,
        ),
    )


@router.post("/auth/logout")
async def logout(
    response: Response,
    ctx: Annotated[AuthContext, Depends(get_auth_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
    cf_refresh: Annotated[str | None, Cookie()] = None,
) -> dict[str, bool]:
    if cf_refresh:
        row = (
            await db.execute(select(RefreshToken).where(RefreshToken.token_hash == hash_token(cf_refresh)))
        ).scalar_one_or_none()
        if row and row.user_id == ctx.user_id:
            row.revoked_at = datetime.now(UTC)
            await db.commit()
    response.delete_cookie("cf_refresh")
    return {"logged_out": True}


@router.get("/me", response_model=MeResponse)
async def get_me(
    ctx: Annotated[AuthContext, Depends(get_auth_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MeResponse:
    user = (await db.execute(select(User).where(User.id == ctx.user_id))).scalar_one()
    return MeResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        org_id=ctx.org_id,
        role=ctx.role,
        email_verified_at=user.email_verified_at,
    )


@router.patch("/me", response_model=MeResponse)
async def update_me(
    payload: ProfileUpdateRequest,
    ctx: Annotated[AuthContext, Depends(get_auth_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MeResponse:
    user = (await db.execute(select(User).where(User.id == ctx.user_id))).scalar_one()
    user.display_name = payload.display_name
    await db.commit()
    await db.refresh(user)
    return MeResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        org_id=ctx.org_id,
        role=ctx.role,
        email_verified_at=user.email_verified_at,
    )


@router.post("/me/password")
async def change_password(
    payload: PasswordChangeRequest,
    request: Request,
    ctx: Annotated[AuthContext, Depends(get_auth_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, bool]:
    req_id = getattr(request.state, "request_id", "req")
    user = (await db.execute(select(User).where(User.id == ctx.user_id))).scalar_one()
    if not verify_password(payload.current_password, user.password_hash):
        raise api_error(status.HTTP_401_UNAUTHORIZED, "invalid_credentials", "Current password incorrect.", req_id)
    if is_password_breached(payload.new_password):
        raise api_error(status.HTTP_422_UNPROCESSABLE_ENTITY, "validation_error", "Password too weak.", req_id)
    user.password_hash = hash_password(payload.new_password)
    await record_audit(db, action="auth.password_changed", organization_id=ctx.org_id, actor_user_id=ctx.user_id)
    await db.commit()
    return {"updated": True}
