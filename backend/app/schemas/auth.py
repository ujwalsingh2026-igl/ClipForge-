"""Authentication and user profile schemas."""

from datetime import datetime

from pydantic import EmailStr, Field

from app.schemas.common import StrictSchema


class RegisterRequest(StrictSchema):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    display_name: str = Field(min_length=1, max_length=120)
    accept_terms: bool


class RegisterResponse(StrictSchema):
    id: str
    email: EmailStr
    verification_sent: bool


class LoginRequest(StrictSchema):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserSummary(StrictSchema):
    id: str
    email: EmailStr
    display_name: str
    org_id: str
    role: str


class LoginResponse(StrictSchema):
    access_token: str
    expires_in: int
    user: UserSummary


class ProfileUpdateRequest(StrictSchema):
    display_name: str = Field(min_length=1, max_length=120)


class PasswordChangeRequest(StrictSchema):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


class MeResponse(StrictSchema):
    id: str
    email: EmailStr
    display_name: str
    org_id: str
    role: str
    email_verified_at: datetime | None = None
