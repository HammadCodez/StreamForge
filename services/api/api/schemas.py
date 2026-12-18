"""HTTP request and response bodies (Pydantic at every boundary, CLAUDE §6.1)."""

import re
import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from api.models import Role, VideoStatus
from api.security import BCRYPT_MAX_BYTES, MIN_PASSWORD_CHARS
from api.storage import MAX_UPLOAD_BYTES

# Deliberately loose: one @, a dot in the domain, no spaces. Real proof is the admin's
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_EMAIL_CHARS = 320


def _email(value: str) -> str:
    value = value.strip().lower()
    if not _EMAIL.fullmatch(value):
        raise ValueError("not an email address")
    return value


def _new_password(value: str) -> str:
    if len(value) < MIN_PASSWORD_CHARS:
        raise ValueError(f"at least {MIN_PASSWORD_CHARS} characters")
    if len(value.encode()) > BCRYPT_MAX_BYTES:
        raise ValueError(f"at most {BCRYPT_MAX_BYTES} bytes")
    return value


Email = Annotated[str, Field(max_length=MAX_EMAIL_CHARS), AfterValidator(_email)]
NewPassword = Annotated[str, AfterValidator(_new_password)]
Name = Annotated[str, Field(min_length=1, max_length=200)]


class _Body(BaseModel):
    # Unknown fields are refused, so a client cannot slip in tenant_id or role
    model_config = ConfigDict(extra="forbid")


class LoginRequest(_Body):
    email: Email
    password: str = Field(max_length=1000)


class TokenResponse(BaseModel):
    access_token: str
    # OAuth2 token type name, not a credential
    token_type: str = "bearer"  # noqa: S105
    expires_in: int
    must_change_password: bool


class ChangePasswordRequest(_Body):
    current_password: str = Field(max_length=1000)
    new_password: NewPassword


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    name: str
    role: Role
    is_active: bool
    must_change_password: bool
    created_at: datetime


class MeOut(UserOut):
    tenant_id: uuid.UUID
    tenant_name: str


class CreateUserRequest(_Body):
    email: Email
    name: Name
    role: Role


class UpdateUserRequest(_Body):
    name: Name | None = None
    role: Role | None = None
    is_active: bool | None = None


class UserWithPassword(BaseModel):
    """A temporary password, shown to the admin once and never stored in clear (F8)."""

    user: UserOut
    temporary_password: str


# --- Videos ---------------------------------------------------------------------------

MAX_TITLE_CHARS = 300
MAX_FILENAME_CHARS = 300


def _display_filename(value: str) -> str:
    """Keep only the last path component. Display only: storage keys are built from ids."""
    name = value.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name:
        raise ValueError("file name is empty")
    return name


Title = Annotated[str, Field(min_length=1, max_length=MAX_TITLE_CHARS)]


class UploadInitRequest(_Body):
    title: Title
    filename: Annotated[
        str, Field(max_length=MAX_FILENAME_CHARS), AfterValidator(_display_filename)
    ]
    # FR-2: up to 5 GB; also enforced by the signed Content-Length
    size_bytes: int = Field(gt=0, le=MAX_UPLOAD_BYTES)
    content_type: str = Field(max_length=100)


class UploadInitResponse(BaseModel):
    video_id: uuid.UUID
    upload_url: str
    method: str = "PUT"
    expires_in: int
    status: VideoStatus


class UpdateVideoRequest(_Body):
    title: Title


class VideoSummary(BaseModel):
    id: uuid.UUID
    title: str
    original_filename: str
    status: VideoStatus
    owner_id: uuid.UUID
    owner_name: str
    duration_s: float | None
    size_bytes: int
    created_at: datetime
    updated_at: datetime
    # Signed thumbnail link once COMPLETED (G2: by convention under the HLS prefix)
    thumbnail_url: str | None = None


class VideoPage(BaseModel):
    items: list[VideoSummary]
    total: int
    page: int
    page_size: int


class StatusStep(BaseModel):
    """One entry of the S22 stepper: the status and when it was entered (G1)."""

    status: VideoStatus
    at: datetime


class AttemptOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    attempt: int
    worker_id: str | None
    started_at: datetime | None
    finished_at: datetime | None
    queue_wait_s: float | None
    job_s: float | None
    failed: bool


class RenditionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    height: int
    bitrate_kbps: int


class PlaybackOut(BaseModel):
    """S11: where the player loads the stream. URLs are relative to the gateway origin
    and must not be logged: each one is a working credential until `expires_at`."""

    master_url: str
    thumbnail_url: str
    expires_at: datetime
    renditions: list[RenditionOut]


class VideoStatusOut(BaseModel):
    """Lightweight body for the 3 s status poll (D3)."""

    id: uuid.UUID
    status: VideoStatus
    attempt: int | None
    failure_reason: str | None
    retryable: bool
    updated_at: datetime
    timeline: list[StatusStep]


class VideoDetail(VideoSummary):
    timeline: list[StatusStep]
    attempts: list[AttemptOut]
    renditions: list[RenditionOut]
    failure_reason: str | None
    retryable: bool
    can_manage: bool
