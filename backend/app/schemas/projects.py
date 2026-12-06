"""Project schemas."""

from datetime import datetime
from typing import Any

from pydantic import Field

from app.schemas.common import StrictSchema


class ProjectCreate(StrictSchema):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    default_template_id: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)


class ProjectUpdate(StrictSchema):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    default_template_id: str | None = None
    settings: dict[str, Any] | None = None


class ProjectResponse(StrictSchema):
    id: str
    organization_id: str
    name: str
    description: str | None
    default_template_id: str | None
    settings: dict[str, Any]
    created_at: datetime
    updated_at: datetime
