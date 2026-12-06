"""Shared strict Pydantic v2 base schemas and standard API envelopes."""

from typing import Any

from pydantic import BaseModel, ConfigDict


class StrictSchema(BaseModel):
    """Base schema forbidding undeclared fields."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)


class ErrorDetail(StrictSchema):
    field: str | None = None
    issue: str


class ErrorBody(StrictSchema):
    code: str
    message: str
    details: list[ErrorDetail] = []
    request_id: str


class ErrorEnvelope(StrictSchema):
    error: ErrorBody


class PaginatedResponse(StrictSchema):
    items: list[Any]
    next_cursor: str | None = None
