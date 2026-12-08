"""Database tables (A2 §2.3), the source of truth for database shapes inside the API.

Additions to A2's schema, recorded as deviations (decisions 2026-12-09): users.name,
is_active, must_change_password (G3); videos.original_filename (G7) and etag (dedup key);
video_status_events (G1: status timeline and queue wait). Every row carries tenant_id or
hangs off a row that does, so every query can be filtered by tenant.
"""

import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from shared.contracts.messages import JobStatus


class Base(DeclarativeBase):
    pass


class Role(StrEnum):
    ADMIN = "admin"
    CREATOR = "creator"
    VIEWER = "viewer"


class VideoStatus(StrEnum):
    """The job state machine (CLAUDE §4). Transitions only move forward."""

    PENDING = "PENDING"
    UPLOADED = "UPLOADED"
    QUEUED = "QUEUED"
    PROCESSING = JobStatus.PROCESSING.value
    COMPLETED = JobStatus.COMPLETED.value
    FAILED = JobStatus.FAILED.value


# Forward order; a status event that would move a video backwards is ignored
STATUS_ORDER = {s: i for i, s in enumerate(VideoStatus)}
TERMINAL = {VideoStatus.COMPLETED, VideoStatus.FAILED}

ROLE_ENUM = Enum(Role, name="user_role", values_callable=lambda e: [m.value for m in e])
STATUS_ENUM = Enum(VideoStatus, name="video_status", values_callable=lambda e: [m.value for m in e])


def _id() -> Mapped[uuid.UUID]:
    # Random UUIDs, never sequential ids (CLAUDE §7.2)
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[uuid.UUID] = _id()
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    plan: Mapped[str] = mapped_column(String(50), nullable=False, default="standard")
    quotas: Mapped[dict[str, float]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = _now()


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id"), nullable=False, index=True
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[Role] = mapped_column(ROLE_ENUM, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = _now()


class Video(Base):
    __tablename__ = "videos"
    __table_args__ = (
        Index("ix_videos_tenant_status", "tenant_id", "status"),
        Index("ix_videos_tenant_created", "tenant_id", "created_at"),
    )
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(300), nullable=False)
    raw_key: Mapped[str] = mapped_column(String(500), nullable=False, unique=True)
    # ETag of the uploaded object; with bucket + key it is the dedup key (A2 §2.4)
    etag: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[VideoStatus] = mapped_column(STATUS_ENUM, nullable=False)
    duration_s: Mapped[float | None] = mapped_column(Float)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Rendition(Base):
    __tablename__ = "renditions"
    video_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("videos.id", ondelete="CASCADE"), primary_key=True
    )
    height: Mapped[int] = mapped_column(Integer, primary_key=True)
    bitrate_kbps: Mapped[int] = mapped_column(Integer, nullable=False)
    playlist_key: Mapped[str] = mapped_column(String(500), nullable=False)


class Job(Base):
    """One delivery of a transcode job to a worker (attempt = delivery count + 1)."""

    __tablename__ = "jobs"
    id: Mapped[uuid.UUID] = _id()
    video_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("videos.id", ondelete="CASCADE"), nullable=False, index=True
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    worker_id: Mapped[str | None] = mapped_column(String(100))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    queue_wait_s: Mapped[float | None] = mapped_column(Float)
    job_s: Mapped[float | None] = mapped_column(Float)
    error: Mapped[str | None] = mapped_column(Text)


class VideoStatusEvent(Base):
    """Every status a video entered, with when (G1): the timeline and queue-wait source."""

    __tablename__ = "video_status_events"
    id: Mapped[uuid.UUID] = _id()
    video_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("videos.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), nullable=False)
    status: Mapped[VideoStatus] = mapped_column(STATUS_ENUM, nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)


class UsageRecord(Base):
    """Metered usage per tenant per month (FR-8), the billing and cost-validation input."""

    __tablename__ = "usage_records"
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    month: Mapped[date] = mapped_column(Date, primary_key=True)
    transcode_minutes: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    delivered_gb: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    stored_gb_month: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id"), nullable=False, index=True
    )
    actor: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    target: Mapped[str | None] = mapped_column(String(200))
    ts: Mapped[datetime] = _now()
