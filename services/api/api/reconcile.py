"""Reconciliation: the safety net for lost events (A2 §2.5, D8).

Every minute: a video stuck in UPLOADED for over 10 minutes (lost webhook publish, bridge
crash between claim and publish, failed retry publish) is republished; a video left
PENDING for 24 hours (upload never finished) is marked FAILED and its object removed.
`FOR UPDATE SKIP LOCKED` lets several API replicas run this without doing a row twice.
"""

import asyncio
import logging
from datetime import timedelta

from prometheus_client import Counter
from sqlalchemy import select

from api.broker import Broker
from api.db import sessions
from api.models import Video, VideoStatus
from api.pipeline import UPLOAD_EXPIRED_ERROR, advance, job_for
from api.storage import delete_video_objects
from shared.contracts.messages import hls_prefix, utc_now

log = logging.getLogger("api.reconcile")

RECONCILE_INTERVAL_S = 60
# A2 §2.5: republish anything left in UPLOADED for more than 10 minutes
STUCK_UPLOADED = timedelta(minutes=10)
# D8: an upload not finished within 24 h is abandoned (matches the multipart lifecycle rule)
PENDING_EXPIRY = timedelta(hours=24)
# Rows per pass, so one pass never holds many locks
BATCH = 50

ACTIONS = Counter("streamforge_api_reconcile_total", "Reconciliation actions", ["action"])


async def republish_stuck(broker: Broker) -> int:
    async with sessions()() as session:
        videos = list(
            await session.scalars(
                select(Video)
                .where(
                    Video.status == VideoStatus.UPLOADED,
                    Video.updated_at < utc_now() - STUCK_UPLOADED,
                )
                .limit(BATCH)
                .with_for_update(skip_locked=True)
            )
        )
        for video in videos:
            # Published while the row is locked; if the commit then failed, the job runs
            # twice at worst, and the worker skips a video whose output is complete
            await broker.publish_job(job_for(video))
            advance(session, video, VideoStatus.QUEUED, detail="republished by reconciliation")
            log.warning(
                "stuck upload republished",
                extra={"video_id": str(video.id), "tenant_id": str(video.tenant_id)},
            )
        await session.commit()
    ACTIONS.labels("republished").inc(len(videos))
    return len(videos)


async def expire_pending() -> int:
    async with sessions()() as session:
        videos = list(
            await session.scalars(
                select(Video)
                .where(
                    Video.status == VideoStatus.PENDING,
                    Video.created_at < utc_now() - PENDING_EXPIRY,
                )
                .limit(BATCH)
                .with_for_update(skip_locked=True)
            )
        )
        for video in videos:
            # Compensation: whatever part of the upload exists is removed with it
            await delete_video_objects(video.raw_key, hls_prefix(video.tenant_id, video.id))
            if advance(session, video, VideoStatus.FAILED, detail="upload not completed"):
                video.error = UPLOAD_EXPIRED_ERROR
            log.info("abandoned upload expired", extra={"video_id": str(video.id)})
        await session.commit()
    ACTIONS.labels("expired").inc(len(videos))
    return len(videos)


async def run(broker: Broker) -> None:
    """Background loop for the life of the process; one failed pass does not stop it."""
    while True:
        try:
            await republish_stuck(broker)
            await expire_pending()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("reconciliation pass failed")
        await asyncio.sleep(RECONCILE_INTERVAL_S)
