"""Source upload, URL import, and media inspection schemas."""

from datetime import datetime

from pydantic import Field

from app.schemas.common import StrictSchema

ALLOWED_VIDEO_EXTENSIONS = {"mp4", "mov", "mkv", "webm", "m4v", "avi"}


class UploadInitRequest(StrictSchema):
    project_id: str
    filename: str = Field(min_length=1, max_length=300)
    size_bytes: int = Field(gt=0)
    mime_type: str = Field(min_length=3, max_length=100)
    title: str = Field(min_length=1, max_length=300)
    rights_attested: bool
    language: str | None = Field(default=None, max_length=20)


class UploadInitResponse(StrictSchema):
    upload_id: str
    source_id: str
    chunk_size: int
    total_chunks: int
    expires_at: datetime


class ChunkUploadResponse(StrictSchema):
    received: list[int]
    remaining: int


class UploadCompleteResponse(StrictSchema):
    source_id: str
    status: str
    job_id: str | None = None
    duplicate_of_source_id: str | None = None


class ImportUrlRequest(StrictSchema):
    project_id: str
    url: str = Field(min_length=8, max_length=2048)
    title: str = Field(min_length=1, max_length=300)
    rights_attested: bool
    language: str | None = Field(default=None, max_length=20)


class SourceResponse(StrictSchema):
    id: str
    organization_id: str
    project_id: str
    origin: str
    title: str
    original_filename: str | None
    sha256: str | None
    size_bytes: int | None
    duration_ms: int | None
    width: int | None
    height: int | None
    fps: float | None
    language: str | None
    status: str
    failure_code: str | None
    created_at: datetime
    updated_at: datetime
