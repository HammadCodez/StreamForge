"""Internal HTTP contract between the event-bridge and the API (never routed by Nginx).

The bridge is stateless; the API's video row is the dedup store. The bridge claims an
upload, and only the first claim of a PENDING video is told to publish the job (FR-3,
dedup key bucket + key + ETag, A2 §2.4).
"""

from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from shared.contracts.messages import TranscodeJob

# Paths on the API, shared so the two ends cannot drift
CLAIM_PATH = "/internal/uploads/claim"
QUEUED_PATH = "/internal/uploads/queued"


class _Internal(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class UploadClaim(_Internal):
    """One s3:ObjectCreated record, normalised by the bridge (key URL-decoded, ETag unquoted)."""

    bucket: str
    key: str
    etag: str
    size_bytes: int = Field(ge=0)


class ClaimAction(StrEnum):
    PUBLISH = "publish"  # first claim: publish `job`, then report it queued
    DUPLICATE = "duplicate"  # already claimed (a repeated webhook): do nothing
    IGNORE = "ignore"  # no such video (deleted, stray object): do nothing


class ClaimResult(_Internal):
    action: ClaimAction
    job: TranscodeJob | None = None


class QueuedNotice(_Internal):
    """Sent after the broker confirmed the job: the video moves UPLOADED -> QUEUED."""

    video_id: UUID
