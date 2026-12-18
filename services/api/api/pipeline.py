"""The job state machine in one place (CLAUDE §4): every status change goes through here."""

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from api.models import STATUS_ORDER, TERMINAL, Video, VideoStatus, VideoStatusEvent
from shared.contracts.messages import TranscodeJob, utc_now
from shared.contracts.names import RAW_BUCKET

# videos.error for an upload never finished within 24 h (D8); not retryable
UPLOAD_EXPIRED_ERROR = "upload not completed"


def advance(
    session: AsyncSession,
    video: Video,
    new: VideoStatus,
    at: datetime | None = None,
    detail: str | None = None,
) -> bool:
    """Move the video forward to `new` and record when (G1). Returns False, changing
    nothing, if that would move it backwards or out of a terminal state: messages arrive
    twice and out of order, so a late or repeated event must be harmless.
    Only an explicit retry (D5) leaves FAILED, and it does not come through here."""
    if video.status in TERMINAL or STATUS_ORDER[new] <= STATUS_ORDER[video.status]:
        return False
    video.status = new
    session.add(
        VideoStatusEvent(
            video_id=video.id,
            tenant_id=video.tenant_id,
            status=new,
            at=at or utc_now(),
            detail=detail,
        )
    )
    return True


def normalise_etag(etag: str) -> str:
    """S3 HEAD returns the ETag quoted, the webhook unquoted: compare without quotes."""
    return etag.strip().strip('"')


def claim(session: AsyncSession, video: Video, etag: str) -> TranscodeJob | None:
    """The upload happened: PENDING -> UPLOADED, and the job to publish. None if the video
    was already claimed. Idempotency check for FR-3: callers hold the row lock, so of two
    deliveries of the same event only one sees PENDING."""
    if video.status != VideoStatus.PENDING:
        return None
    video.etag = normalise_etag(etag)
    advance(session, video, VideoStatus.UPLOADED)
    return job_for(video)


def job_for(video: Video) -> TranscodeJob:
    """The job message for a video (published by the bridge, or by the API on retry and
    reconciliation). enqueued_at is now, so the worker's queue-wait figure is honest."""
    return TranscodeJob(
        video_id=video.id,
        tenant_id=video.tenant_id,
        raw_bucket=RAW_BUCKET,
        raw_key=video.raw_key,
        etag=video.etag or "",
        enqueued_at=utc_now(),
    )
