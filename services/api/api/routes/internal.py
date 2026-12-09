"""Routes for the event-bridge only. Not routed by Nginx, and token-protected anyway
(defence in depth: a container on the network still cannot enqueue jobs without it)."""

import logging
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from api.deps import Session
from api.errors import UNAUTHENTICATED, api_error
from api.models import Video, VideoStatus
from api.pipeline import advance, job_for, normalise_etag
from api.settings import get_settings
from shared.contracts.internal import (
    CLAIM_PATH,
    QUEUED_PATH,
    ClaimAction,
    ClaimResult,
    QueuedNotice,
    UploadClaim,
)
from shared.contracts.names import RAW_BUCKET

log = logging.getLogger("api.internal")
_bearer = HTTPBearer(auto_error=False)


async def bridge_only(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    expected = get_settings().internal_api_token
    # Constant-time comparison, so response timing does not leak the token
    if credentials is None or not secrets.compare_digest(
        credentials.credentials.encode(), expected.encode()
    ):
        raise api_error(status.HTTP_401_UNAUTHORIZED, UNAUTHENTICATED, "Not allowed.")


router = APIRouter(dependencies=[Depends(bridge_only)], include_in_schema=False)


@router.post(CLAIM_PATH, response_model=ClaimResult)
async def claim_upload(body: UploadClaim, session: Session) -> ClaimResult:
    """FR-3: the upload event becomes exactly one job. The row lock serialises two
    deliveries of the same webhook; only the one that sees PENDING gets `publish`."""
    if body.bucket != RAW_BUCKET:
        return ClaimResult(action=ClaimAction.IGNORE)
    video = await session.scalar(select(Video).where(Video.raw_key == body.key).with_for_update())
    if video is None:
        # Deleted before the event arrived (D6), or an object the API never issued
        return ClaimResult(action=ClaimAction.IGNORE)
    ctx = {"video_id": str(video.id), "tenant_id": str(video.tenant_id)}
    # Idempotency check: anything past PENDING was already claimed (a repeated webhook)
    if video.status != VideoStatus.PENDING:
        log.info("duplicate upload event ignored", extra=ctx)
        return ClaimResult(action=ClaimAction.DUPLICATE)
    video.etag = normalise_etag(body.etag)
    advance(session, video, VideoStatus.UPLOADED)
    job = job_for(video)
    await session.commit()
    log.info("upload claimed", extra=ctx)
    return ClaimResult(action=ClaimAction.PUBLISH, job=job)


@router.post(QUEUED_PATH, status_code=status.HTTP_204_NO_CONTENT)
async def mark_queued(body: QueuedNotice, session: Session) -> None:
    """The broker confirmed the job. Forward only: if a worker already reported
    PROCESSING (it can be faster than this call), nothing changes."""
    video = await session.scalar(select(Video).where(Video.id == body.video_id).with_for_update())
    if video is not None and advance(session, video, VideoStatus.QUEUED):
        await session.commit()
