"""RabbitMQ for the API: the status consumer, the dead-letter consumer and the job publisher.

The worker reports; the API records (database per service, A2 §2.4). Every handler is
idempotent, because messages can arrive twice and out of order, and acks only after the
database commit: a crash before commit means a redelivery, never a lost status.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import date

import aio_pika
from aio_pika.abc import AbstractIncomingMessage, AbstractRobustConnection
from prometheus_client import Counter
from pydantic import ValidationError
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from api.db import sessions
from api.models import Job, Rendition, UsageRecord, Video, VideoStatus
from api.pipeline import advance
from api.settings import get_settings
from api.storage import delete_video_objects
from shared.contracts.messages import JobStatus, StatusEvent, TranscodeJob, hls_prefix
from shared.contracts.names import (
    API_DEAD_LETTER_QUEUE,
    JOBS_EXCHANGE,
    JOBS_ROUTING_KEY,
    STATUS_QUEUE,
)

log = logging.getLogger("api.broker")

# Status events are tiny; a modest prefetch keeps the consumer busy without hoarding
PREFETCH = 20
# A failing handler (e.g. Postgres restarting) waits before the message is requeued, so
# the consumer does not spin
HANDLER_RETRY_DELAY_S = 2.0
# A crashed consumer loop restarts after this long
CONSUMER_RESTART_DELAY_S = 5.0
CONNECT_TIMEOUT_S = 10
PUBLISH_TIMEOUT_S = 10
# Marks an attempt that a later delivery superseded (killed or retried worker)
SUPERSEDED_ERROR = "superseded by a later delivery"
# videos.error for a dead-lettered job with no FAILED event from the worker
DEAD_LETTER_ERROR = "dead-lettered after repeated failures"

EVENTS = Counter(
    "streamforge_api_broker_messages_total",
    "Messages handled by the API's consumers",
    ["queue", "outcome"],
)

Handler = Callable[[AsyncSession, bytes, AbstractIncomingMessage], Awaitable[str]]


def amqp_url() -> str:
    s = get_settings()
    return (
        f"amqp://{s.rabbitmq_default_user}:{s.rabbitmq_default_pass}"
        f"@{s.rabbitmq_host}:{s.rabbitmq_port}/"
    )


async def _locked_video(session: AsyncSession, video_id: object) -> Video | None:
    """Row lock: two events for the same video are applied one after the other."""
    return await session.scalar(select(Video).where(Video.id == video_id).with_for_update())


async def _add_usage(session: AsyncSession, video: Video, minutes: float, day: date) -> None:
    """FR-8 metering: transcode minutes per tenant per month (source minutes)."""
    month = day.replace(day=1)
    stmt = insert(UsageRecord).values(
        tenant_id=video.tenant_id, month=month, transcode_minutes=minutes
    )
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=[UsageRecord.tenant_id, UsageRecord.month],
            set_={"transcode_minutes": UsageRecord.transcode_minutes + minutes},
        )
    )


async def handle_status(session: AsyncSession, body: bytes, _msg: AbstractIncomingMessage) -> str:
    """Apply one worker status event. Returns the outcome label for metrics."""
    event = StatusEvent.model_validate_json(body)
    video = await _locked_video(session, event.video_id)
    if video is None or video.tenant_id != event.tenant_id:
        # D6: the video was deleted. A worker that finished anyway left HLS output
        # behind: compensate by deleting it, so nothing orphaned is stored or billed
        if event.status == JobStatus.COMPLETED:
            await delete_video_objects(None, hls_prefix(event.tenant_id, event.video_id))
        return "deleted_video"

    attempt = event.delivery_count + 1
    job = await session.scalar(select(Job).where(Job.video_id == video.id, Job.attempt == attempt))
    if job is None:
        job = Job(video_id=video.id, attempt=attempt)
        session.add(job)
    job.worker_id = event.worker_id

    if event.status == JobStatus.PROCESSING:
        job.started_at = job.started_at or event.occurred_at
        job.queue_wait_s = event.queue_wait_seconds
        # Earlier deliveries that never finished were killed or failed-and-retried workers
        # (the worker reports nothing for a non-final failure)
        await session.execute(
            update(Job)
            .where(Job.video_id == video.id, Job.attempt < attempt, Job.finished_at.is_(None))
            .values(finished_at=event.occurred_at, error=SUPERSEDED_ERROR)
        )
        changed = advance(session, video, VideoStatus.PROCESSING, event.occurred_at)
    elif event.status == JobStatus.COMPLETED:
        job.finished_at = event.occurred_at
        job.job_s = event.job_seconds
        changed = advance(session, video, VideoStatus.COMPLETED, event.occurred_at)
        # Only on the transition: a duplicate COMPLETED must not bill twice
        if changed:
            video.duration_s = event.duration_s
            video.error = None
            await session.execute(delete(Rendition).where(Rendition.video_id == video.id))
            for r in event.renditions:
                session.add(
                    Rendition(
                        video_id=video.id,
                        height=r.height,
                        bitrate_kbps=r.bitrate_kbps,
                        playlist_key=r.playlist_key,
                    )
                )
            if event.duration_s:
                await _add_usage(session, video, event.duration_s / 60, event.occurred_at.date())
    else:  # FAILED: validation rejection, or the last delivery failed
        job.finished_at = event.occurred_at
        job.error = event.error
        changed = advance(session, video, VideoStatus.FAILED, event.occurred_at)
        if changed:
            video.error = event.error
    return f"{event.status.value.lower()}_{'applied' if changed else 'ignored'}"


async def handle_dead_letter(
    session: AsyncSession, body: bytes, msg: AbstractIncomingMessage
) -> str:
    """FR-6: a dead-lettered job means its video FAILED. Usually the worker already said
    so (then this is a no-op); after a kill on the last delivery, this is the only signal."""
    job = TranscodeJob.model_validate_json(body)
    video = await _locked_video(session, job.video_id)
    if video is None or video.tenant_id != job.tenant_id:
        return "deleted_video"
    deaths = msg.headers.get("x-death") or []
    reason = ""
    if isinstance(deaths, list) and deaths and isinstance(deaths[0], dict):
        reason = str(deaths[0].get("reason", ""))
    if advance(session, video, VideoStatus.FAILED, detail=f"dead-lettered ({reason})"):
        video.error = f"{DEAD_LETTER_ERROR} ({reason})"
        return "failed_applied"
    return "already_terminal"


async def _process(queue_name: str, handler: Handler, message: AbstractIncomingMessage) -> None:
    try:
        async with sessions()() as session:
            outcome = await handler(session, message.body, message)
            await session.commit()
    except ValidationError:
        # A message no version of the contract can read will never succeed: drop it
        # (logged) rather than redeliver it for ever
        log.exception("unreadable message dropped from %s", queue_name)
        EVENTS.labels(queue_name, "unreadable").inc()
        await message.ack()
        return
    except Exception:
        log.exception("handler failed on %s; message requeued", queue_name)
        EVENTS.labels(queue_name, "error").inc()
        await asyncio.sleep(HANDLER_RETRY_DELAY_S)
        # nack, not reject: on RabbitMQ 4.3 nack does not count towards the quorum queue's
        # delivery limit, so a Postgres outage cannot make the broker drop status events
        await message.nack(requeue=True)
        return
    # Ack point: only after the commit, so a recorded status is never lost
    await message.ack()
    EVENTS.labels(queue_name, outcome).inc()


class Broker:
    """One robust connection per API process, shared by the consumers and the publisher."""

    def __init__(self) -> None:
        self.connection: AbstractRobustConnection | None = None
        self.publish_channel: aio_pika.abc.AbstractChannel | None = None
        self.tasks: list[asyncio.Task[None]] = []

    async def start(self) -> None:
        self.connection = await aio_pika.connect_robust(amqp_url(), timeout=CONNECT_TIMEOUT_S)
        # Publisher confirms: publish() returns only once the broker has the job
        self.publish_channel = await self.connection.channel(publisher_confirms=True)
        for queue_name, handler in (
            (STATUS_QUEUE, handle_status),
            (API_DEAD_LETTER_QUEUE, handle_dead_letter),
        ):
            self.tasks.append(asyncio.create_task(self._consume(queue_name, handler)))

    async def _consume(self, queue_name: str, handler: Handler) -> None:
        """Consume one queue for ever; restart after an unexpected error."""
        while True:
            try:
                if self.connection is None:
                    raise RuntimeError("broker not started")
                channel = await self.connection.channel()
                await channel.set_qos(prefetch_count=PREFETCH)
                # Passive: broker-init owns the topology; services never redefine it
                queue = await channel.declare_queue(queue_name, passive=True)
                log.info("consuming %s", queue_name)
                async with queue.iterator() as messages:
                    async for message in messages:
                        await _process(queue_name, handler, message)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("consumer for %s stopped; restarting", queue_name)
                await asyncio.sleep(CONSUMER_RESTART_DELAY_S)

    async def publish_job(self, job: TranscodeJob) -> None:
        """Publish a transcode job, persistent, and wait for the broker's confirm."""
        if self.publish_channel is None:
            raise RuntimeError("broker not started")
        exchange = await self.publish_channel.get_exchange(JOBS_EXCHANGE, ensure=False)
        await exchange.publish(
            aio_pika.Message(
                job.model_dump_json().encode(),
                content_type="application/json",
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            ),
            routing_key=JOBS_ROUTING_KEY,
            mandatory=True,
            timeout=PUBLISH_TIMEOUT_S,
        )

    async def stop(self) -> None:
        for task in self.tasks:
            task.cancel()
        for task in self.tasks:
            with suppress(asyncio.CancelledError):
                await task
        if self.connection is not None:
            await self.connection.close()


broker = Broker()
