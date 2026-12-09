"""Message shapes that cross a service boundary (A2 §2.4). Defined once, imported by both ends.

Rolling updates run old and new services side by side, so models ignore unknown fields:
a newer producer may add an optional field without breaking an older consumer. A change
in the meaning of a field bumps `schema_version` instead.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

# Longest error text carried in a status event; FFmpeg stderr tails can be huge
MAX_ERROR_CHARS = 2000
# A FAILED event whose error starts with this was rejected by validation (ffprobe): retrying
# cannot fix it, so the API does not offer a retry (D5)
INVALID_INPUT_ERROR_PREFIX = "invalid input: "


def utc_now() -> datetime:
    """Timezone-aware now, so timestamps compare correctly across services."""
    return datetime.now(UTC)


class _Message(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class TranscodeJob(_Message):
    """One uploaded video to transcode. Published to the jobs exchange by the event-bridge."""

    schema_version: Literal[1] = 1
    video_id: UUID
    tenant_id: UUID
    raw_bucket: str
    raw_key: str
    # ETag of the uploaded object; part of the event-bridge dedup key (bucket + key + ETag)
    etag: str
    # When the job was queued; the worker uses it to report queue wait (A3 metric)
    enqueued_at: datetime


class JobStatus(StrEnum):
    """Statuses the worker reports. Earlier states (PENDING..QUEUED) belong to other services."""

    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class Rendition(_Message):
    """One HLS variant in the output ladder."""

    height: int
    bitrate_kbps: int
    playlist_key: str


class StatusEvent(_Message):
    """Progress of one job. Consumed by the API, the only writer to PostgreSQL."""

    schema_version: Literal[1] = 1
    video_id: UUID
    tenant_id: UUID
    status: JobStatus
    occurred_at: datetime = Field(default_factory=utc_now)
    worker_id: str
    # Worker image version (optional, added for rolling updates; older workers omit it)
    worker_version: str | None = None
    # Which delivery of the job this is: 0 on the first, then x-delivery-count
    delivery_count: int = 0
    error: str | None = Field(default=None, max_length=MAX_ERROR_CHARS)
    queue_wait_seconds: float | None = None
    # Filled on COMPLETED
    duration_s: float | None = None
    transcode_seconds: float | None = None
    # Whole job wall time (download + encode + upload): the worker-seconds that cost is built on
    job_seconds: float | None = None
    master_key: str | None = None
    thumbnail_key: str | None = None
    renditions: list[Rendition] = Field(default_factory=list)


def status_routing_key(status: JobStatus) -> str:
    """Topic routing key for a status event, matched by `video.status.#`."""
    return f"video.status.{status.value.lower()}"


def video_prefix(tenant_id: UUID, video_id: UUID) -> str:
    """Object key prefix for one video; tenant first, for isolation and metering (A2 §2.3)."""
    return f"{tenant_id}/{video_id}/"


def raw_key(tenant_id: UUID, video_id: UUID) -> str:
    """Where the uploaded original lives in the raw-uploads bucket. Built by the server from
    ids, never from the user's file name (CLAUDE §7.3)."""
    return f"{video_prefix(tenant_id, video_id)}source"


def hls_prefix(tenant_id: UUID, video_id: UUID) -> str:
    """Where a video's HLS output lives in the transcoded-streams bucket."""
    return f"{video_prefix(tenant_id, video_id)}hls/"
