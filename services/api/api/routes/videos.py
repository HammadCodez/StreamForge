"""Videos: upload-init, catalogue, status, edit, delete (S10, S20, S21, S22; FR-2, FR-5, FR-8).

Visibility (D4 and the access matrix): a video is visible to a user of the same tenant
when it is COMPLETED, or they own it, or they are an admin. Anything else is a 404, so
neither another tenant's videos nor a colleague's unfinished uploads can be probed.
Editing or deleting needs ownership (creator role or above) or admin; a visible video the
caller cannot manage is a 403.
"""

import logging
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status
from sqlalchemy import ColumnElement, and_, delete, func, or_, select

from api import audit, playback
from api.broker import broker
from api.deps import Creator, CurrentUser, Principal, Session
from api.errors import FORBIDDEN, api_error, not_found
from api.models import (
    Job,
    Rendition,
    Role,
    User,
    Video,
    VideoStatus,
    VideoStatusEvent,
)
from api.pipeline import UPLOAD_EXPIRED_ERROR, advance, job_for
from api.schemas import (
    AttemptOut,
    PlaybackOut,
    RenditionOut,
    StatusStep,
    UpdateVideoRequest,
    UploadInitRequest,
    UploadInitResponse,
    VideoDetail,
    VideoPage,
    VideoStatusOut,
    VideoSummary,
)
from api.storage import PRESIGN_TTL_S, delete_video_objects, presign_upload
from shared.contracts.messages import (
    INVALID_INPUT_ERROR_PREFIX,
    hls_prefix,
    raw_key,
    utc_now,
)

log = logging.getLogger("api.videos")
router = APIRouter(prefix="/videos")

DEFAULT_PAGE_SIZE = 24
MAX_PAGE_SIZE = 100

# S22: failure reasons in plain words; raw worker/FFmpeg text stays in the logs
INVALID_INPUT_REASON = "This file is not a video we can process. Upload a different file."
EXHAUSTED_REASON = "Processing failed after repeated attempts."
EXPIRED_REASON = "The upload was not completed. Upload the file again."


def visible_to(principal: Principal) -> ColumnElement[bool]:
    """SQL condition for the videos this user may see (D4). Tenant always comes first."""
    same_tenant = Video.tenant_id == principal.tenant_id
    if principal.role == Role.ADMIN:
        return same_tenant
    return and_(
        same_tenant,
        or_(Video.status == VideoStatus.COMPLETED, Video.owner_id == principal.user_id),
    )


def can_manage(principal: Principal, video: Video) -> bool:
    if principal.role == Role.ADMIN:
        return True
    # A creator demoted to viewer keeps ownership but loses the right to edit
    return video.owner_id == principal.user_id and principal.at_least(Role.CREATOR)


async def visible_video(session: Session, principal: Principal, video_id: uuid.UUID) -> Video:
    video = await session.scalar(select(Video).where(Video.id == video_id, visible_to(principal)))
    if video is None:
        raise not_found("Video not found.")
    return video


def managed(principal: Principal, video: Video) -> Video:
    if not can_manage(principal, video):
        raise api_error(status.HTTP_403_FORBIDDEN, FORBIDDEN, "You cannot change this video.")
    return video


def describe_failure(video: Video) -> tuple[str | None, bool]:
    """(plain-sentence reason, retryable) for a FAILED video (S22, D5)."""
    if video.status != VideoStatus.FAILED:
        return None, False
    if (video.error or "").startswith(INVALID_INPUT_ERROR_PREFIX):
        # Retrying cannot fix a file that is not a video (F3)
        return INVALID_INPUT_REASON, False
    if video.error == UPLOAD_EXPIRED_ERROR:
        # Nothing was uploaded, so there is nothing to process again
        return EXPIRED_REASON, False
    return EXHAUSTED_REASON, True


def _escape_like(text: str) -> str:
    """Search text is matched literally: % and _ are not wildcards for the user."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def _timeline(session: Session, video_id: uuid.UUID) -> list[StatusStep]:
    rows = await session.scalars(
        select(VideoStatusEvent)
        .where(VideoStatusEvent.video_id == video_id)
        .order_by(VideoStatusEvent.at)
    )
    return [StatusStep(status=r.status, at=r.at) for r in rows]


@router.post("/upload-init", response_model=UploadInitResponse, status_code=201)
async def upload_init(
    body: UploadInitRequest, principal: Creator, session: Session
) -> UploadInitResponse:
    """S21 step 1: create the video (PENDING) and hand back a presigned PUT (FR-2).
    The file goes straight from the browser to storage; it never passes through the API."""
    video_id = uuid.uuid4()
    key = raw_key(principal.tenant_id, video_id)
    session.add(
        Video(
            id=video_id,
            tenant_id=principal.tenant_id,  # from the server's user row, never the body
            owner_id=principal.user_id,
            title=body.title,
            original_filename=body.filename,
            raw_key=key,
            status=VideoStatus.PENDING,
            size_bytes=body.size_bytes,
        )
    )
    await session.flush()
    session.add(
        VideoStatusEvent(
            video_id=video_id,
            tenant_id=principal.tenant_id,
            status=VideoStatus.PENDING,
            at=utc_now(),
        )
    )
    audit.record(session, principal.tenant_id, principal.user_id, "video_created", str(video_id))
    await session.commit()
    log.info(
        "upload initiated",
        extra={"video_id": str(video_id), "tenant_id": str(principal.tenant_id)},
    )
    return UploadInitResponse(
        video_id=video_id,
        upload_url=presign_upload(key, body.size_bytes),
        expires_in=PRESIGN_TTL_S,
        status=VideoStatus.PENDING,
    )


@router.get("", response_model=VideoPage)
async def list_videos(
    principal: CurrentUser,
    session: Session,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    owner: Annotated[str | None, Query()] = None,
    sort: Literal["newest", "oldest", "title"] = "newest",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
) -> VideoPage:
    """S10 library and S20 studio. status: comma-separated; owner: `me` or a user id."""
    conditions: list[ColumnElement[bool]] = [visible_to(principal)]
    if status_filter:
        try:
            wanted = {VideoStatus(s.strip()) for s in status_filter.split(",") if s.strip()}
        except ValueError:
            raise api_error(422, "bad_status", "Unknown status in filter.") from None
        conditions.append(Video.status.in_(wanted))
    if q and q.strip():
        conditions.append(Video.title.ilike(f"%{_escape_like(q.strip())}%", escape="\\"))
    if owner:
        try:
            owner_id = principal.user_id if owner == "me" else uuid.UUID(owner)
        except ValueError:
            raise api_error(422, "bad_owner", "owner must be 'me' or a user id.") from None
        conditions.append(Video.owner_id == owner_id)

    order = {
        "newest": Video.created_at.desc(),
        "oldest": Video.created_at.asc(),
        "title": func.lower(Video.title).asc(),
    }[sort]
    total = await session.scalar(select(func.count()).select_from(Video).where(*conditions))
    rows = await session.execute(
        select(Video, User.name)
        .join(User, User.id == Video.owner_id)
        .where(*conditions)
        .order_by(order, Video.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    now = utc_now()
    items = [
        VideoSummary(
            id=v.id,
            title=v.title,
            original_filename=v.original_filename,
            status=v.status,
            owner_id=v.owner_id,
            owner_name=name,
            duration_s=v.duration_s,
            size_bytes=v.size_bytes,
            created_at=v.created_at,
            updated_at=v.updated_at,
            thumbnail_url=playback.thumbnail_url(v, now),
        )
        for v, name in rows.tuples()
    ]
    return VideoPage(items=items, total=total or 0, page=page, page_size=page_size)


@router.get("/{video_id}", response_model=VideoDetail)
async def get_video(video_id: uuid.UUID, principal: CurrentUser, session: Session) -> VideoDetail:
    """S22 detail and S11 header."""
    video = await visible_video(session, principal, video_id)
    owner_name = await session.scalar(select(User.name).where(User.id == video.owner_id))
    jobs = await session.scalars(select(Job).where(Job.video_id == video.id).order_by(Job.attempt))
    renditions = await session.scalars(
        select(Rendition).where(Rendition.video_id == video.id).order_by(Rendition.height.desc())
    )
    reason, retryable = describe_failure(video)
    return VideoDetail(
        id=video.id,
        title=video.title,
        original_filename=video.original_filename,
        status=video.status,
        owner_id=video.owner_id,
        owner_name=owner_name or "",
        duration_s=video.duration_s,
        size_bytes=video.size_bytes,
        created_at=video.created_at,
        updated_at=video.updated_at,
        thumbnail_url=playback.thumbnail_url(video, utc_now()),
        timeline=await _timeline(session, video.id),
        attempts=[
            AttemptOut(
                attempt=j.attempt,
                worker_id=j.worker_id,
                started_at=j.started_at,
                finished_at=j.finished_at,
                queue_wait_s=j.queue_wait_s,
                job_s=j.job_s,
                failed=j.error is not None,
            )
            for j in jobs
        ],
        renditions=[RenditionOut.model_validate(r) for r in renditions],
        failure_reason=reason,
        retryable=retryable,
        can_manage=can_manage(principal, video),
    )


@router.get("/{video_id}/playback", response_model=PlaybackOut)
async def get_playback(
    video_id: uuid.UUID, principal: CurrentUser, session: Session
) -> PlaybackOut:
    """S11: a signed link to the stream, for anyone who can see the video (D4). Not logged:
    the link is a credential (CLAUDE §7.5)."""
    video = await visible_video(session, principal, video_id)
    if video.status != VideoStatus.COMPLETED:
        raise api_error(
            status.HTTP_409_CONFLICT, "not_ready", "This video is still being processed."
        )
    master_url, thumbnail_url, expires_at = playback.links(video.tenant_id, video.id, utc_now())
    renditions = await session.scalars(
        select(Rendition).where(Rendition.video_id == video.id).order_by(Rendition.height.desc())
    )
    return PlaybackOut(
        master_url=master_url,
        thumbnail_url=thumbnail_url,
        expires_at=expires_at,
        renditions=[RenditionOut.model_validate(r) for r in renditions],
    )


@router.get("/{video_id}/status", response_model=VideoStatusOut)
async def get_status(
    video_id: uuid.UUID, principal: CurrentUser, session: Session
) -> VideoStatusOut:
    """Polled every 3 s while the video is not terminal (D3): small and index-backed."""
    video = await visible_video(session, principal, video_id)
    attempt = await session.scalar(select(func.max(Job.attempt)).where(Job.video_id == video.id))
    reason, retryable = describe_failure(video)
    return VideoStatusOut(
        id=video.id,
        status=video.status,
        attempt=attempt,
        failure_reason=reason,
        retryable=retryable,
        updated_at=video.updated_at,
        timeline=await _timeline(session, video.id),
    )


@router.patch("/{video_id}", response_model=VideoSummary)
async def update_video(
    video_id: uuid.UUID, body: UpdateVideoRequest, principal: CurrentUser, session: Session
) -> VideoSummary:
    video = managed(principal, await visible_video(session, principal, video_id))
    video.title = body.title
    audit.record(session, principal.tenant_id, principal.user_id, "video_updated", str(video.id))
    await session.commit()
    await session.refresh(video)
    owner_name = await session.scalar(select(User.name).where(User.id == video.owner_id))
    return VideoSummary(
        id=video.id,
        title=video.title,
        original_filename=video.original_filename,
        status=video.status,
        owner_id=video.owner_id,
        owner_name=owner_name or "",
        duration_s=video.duration_s,
        size_bytes=video.size_bytes,
        created_at=video.created_at,
        updated_at=video.updated_at,
        thumbnail_url=playback.thumbnail_url(video, utc_now()),
    )


@router.post("/{video_id}/retry", response_model=VideoStatusOut)
async def retry_video(
    video_id: uuid.UUID, principal: CurrentUser, session: Session
) -> VideoStatusOut:
    """D5 / F5: re-queue a FAILED video whose failure retrying can fix.
    Commit first, publish second: the row goes back to UPLOADED, then the job is
    published, then QUEUED. If the publish fails, the video waits in UPLOADED and
    reconciliation republishes it, the same safety net as a lost webhook."""
    managed(principal, await visible_video(session, principal, video_id))
    video = await session.scalar(select(Video).where(Video.id == video_id).with_for_update())
    if video is None:
        raise not_found("Video not found.")
    if not describe_failure(video)[1]:
        raise api_error(
            status.HTTP_409_CONFLICT, "not_retryable", "This video cannot be processed again."
        )
    # Attempt counter reset (F5): the new message starts at delivery 0
    await session.execute(delete(Job).where(Job.video_id == video.id))
    # Leaving FAILED is allowed only here, as an explicit action (CLAUDE §4)
    video.status = VideoStatus.UPLOADED
    video.error = None
    session.add(
        VideoStatusEvent(
            video_id=video.id,
            tenant_id=video.tenant_id,
            status=VideoStatus.UPLOADED,
            at=utc_now(),
            detail="manual retry",
        )
    )
    audit.record(session, principal.tenant_id, principal.user_id, "video_retried", str(video.id))
    await session.commit()

    await broker.publish_job(job_for(video))
    video = await session.scalar(select(Video).where(Video.id == video_id).with_for_update())
    if video is not None and advance(session, video, VideoStatus.QUEUED):
        await session.commit()
    log.info(
        "video retried", extra={"video_id": str(video_id), "tenant_id": str(principal.tenant_id)}
    )
    return await get_status(video_id, principal, session)


@router.delete("/{video_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_video(video_id: uuid.UUID, principal: CurrentUser, session: Session) -> None:
    """FR-8 / D6: removes the original, every rendition and the row; allowed in any state.
    Storage goes first: if it fails the row stays and the delete can simply be repeated.
    Status events that arrive later for this id are ignored by the status consumer (D6)."""
    video = managed(principal, await visible_video(session, principal, video_id))
    hls_deleted = await delete_video_objects(video.raw_key, hls_prefix(video.tenant_id, video.id))
    # jobs, renditions and status events go with the row (ON DELETE CASCADE)
    await session.delete(video)
    audit.record(session, principal.tenant_id, principal.user_id, "video_deleted", str(video_id))
    await session.commit()
    log.info(
        "video deleted",
        extra={
            "video_id": str(video_id),
            "tenant_id": str(principal.tenant_id),
            "status": video.status.value,
        },
    )
    log.debug("hls objects deleted: %d", hls_deleted, extra={"video_id": str(video_id)})
