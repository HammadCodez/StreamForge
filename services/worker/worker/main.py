"""Transcode worker: one job at a time from RabbitMQ, HLS into RustFS, status events out.

Threading model. pika is not thread-safe, and a long encode on the pika thread would stop
AMQP heartbeats, so the broker would drop the connection mid-encode and redeliver the job.
So the encode runs in one background thread, and the main thread keeps servicing the
connection. Every broker call (publish, ack, reject) happens on the main thread.
"""

from __future__ import annotations

import logging
import shutil
import signal
import subprocess  # noqa: S404  # only to log the FFmpeg version at start
import sys
import tempfile
import time
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import FrameType

import pika
from pika.adapters.blocking_connection import BlockingChannel
from pika.spec import Basic, BasicProperties
from pydantic import ValidationError

from shared.contracts.messages import (
    INVALID_INPUT_ERROR_PREFIX,
    MAX_ERROR_CHARS,
    JobStatus,
    Rendition,
    StatusEvent,
    TranscodeJob,
    hls_prefix,
    status_routing_key,
    utc_now,
)
from shared.contracts.names import (
    HLS_BUCKET,
    JOBS_DELIVERY_LIMIT,
    JOBS_QUEUE,
    MASTER_PLAYLIST,
    STATUS_EXCHANGE,
    THUMBNAIL_NAME,
)
from shared.health import Liveness, serve
from shared.logs import configure_logging
from worker import metrics
from worker.settings import Settings
from worker.storage import Storage
from worker.transcode import (
    FFMPEG_BIN,
    LADDER,
    VARIANT_PLAYLIST,
    InvalidInput,
    encode_hls,
    make_thumbnail,
    probe,
)

log = logging.getLogger("worker")

# One job per worker at a time: this is what makes competing consumers a load balancer
PREFETCH = 1
# How long the main loop waits for broker traffic before checking the job thread again
LOOP_TICK_S = 1.0
# Seconds allowed for a TCP connect; the broker is on the same network
CONNECT_TIMEOUT_S = 10
CONNECT_ATTEMPTS = 5
CONNECT_RETRY_DELAY_S = 3
SOURCE_NAME = "source"


@dataclass(frozen=True)
class JobOutput:
    duration_s: float
    transcode_seconds: float
    job_seconds: float


@dataclass(frozen=True)
class InFlight:
    """The one job this worker holds, unacked, while its thread runs."""

    job: TranscodeJob
    delivery_tag: int
    delivery_count: int
    future: Future[JobOutput]


def renditions_for(prefix: str) -> list[Rendition]:
    """The ladder's variant playlists under an HLS prefix."""
    return [
        Rendition(
            height=rung.height,
            bitrate_kbps=rung.bitrate_kbps,
            playlist_key=f"{prefix}v{i}/{VARIANT_PLAYLIST}",
        )
        for i, rung in enumerate(LADDER)
    ]


@contextmanager
def stage(name: str, video_id: str) -> Iterator[None]:
    """Time one stage into the histogram and the log."""
    started = time.monotonic()
    try:
        yield
    finally:
        seconds = round(time.monotonic() - started, 3)
        metrics.STAGE_SECONDS.labels(name).observe(seconds)
        log.info("stage done", extra={"video_id": video_id, "stage": name, "seconds": seconds})


class Worker:
    def __init__(self, settings: Settings, storage: Storage) -> None:
        self.settings = settings
        self.storage = storage
        self.liveness = Liveness(metrics.LIVENESS_STALE_S)
        self.stopping = False
        self.current: InFlight | None = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="job")
        self.jobs_ch: BlockingChannel | None = None
        self.status_ch: BlockingChannel | None = None

    def request_stop(self, signum: int, _frame: FrameType | None) -> None:
        """SIGTERM: take no new job, finish the current one, then exit (rolling update)."""
        log.info("stop requested (signal %s); finishing current job first", signum)
        self.stopping = True

    def connect(self) -> pika.BlockingConnection:
        params = pika.ConnectionParameters(
            host=self.settings.rabbitmq_host,
            port=self.settings.rabbitmq_port,
            credentials=pika.PlainCredentials(
                self.settings.rabbitmq_default_user, self.settings.rabbitmq_default_pass
            ),
            heartbeat=self.settings.rabbitmq_heartbeat_s,
            socket_timeout=CONNECT_TIMEOUT_S,
            connection_attempts=CONNECT_ATTEMPTS,
            retry_delay=CONNECT_RETRY_DELAY_S,
        )
        return pika.BlockingConnection(params)

    def run(self) -> None:
        """Consume until stopped. A lost connection raises: the container restarts and
        RabbitMQ redelivers the unacked job, which is the designed recovery path."""
        connection = self.connect()
        self.jobs_ch = connection.channel()
        self.jobs_ch.basic_qos(prefetch_count=PREFETCH)
        self.status_ch = connection.channel()
        # Publisher confirms: a status event counts as sent only once the broker has it
        self.status_ch.confirm_delivery()
        consumer_tag = self.jobs_ch.basic_consume(JOBS_QUEUE, self.on_message, auto_ack=False)
        consuming = True
        log.info("consuming", extra={"worker_id": self.settings.worker_id})

        while True:
            if self.stopping and consuming:
                self.jobs_ch.basic_cancel(consumer_tag)
                consuming = False
            if self.stopping and self.current is None:
                break
            # Heartbeats and deliveries are serviced here, also while a job thread encodes
            connection.process_data_events(time_limit=LOOP_TICK_S)
            self.liveness.tick()
            if self.current is not None and self.current.future.done():
                self.finish(self.current)
                self.current = None

        connection.close()
        self.executor.shutdown()
        log.info("stopped cleanly")

    def on_message(
        self,
        channel: BlockingChannel,
        method: Basic.Deliver,
        props: BasicProperties,
        body: bytes,
    ) -> None:
        """Accept a delivery: validate, skip finished work, else start the job thread."""
        tag = method.delivery_tag
        # 0 on first delivery; RabbitMQ sets x-delivery-count on each redelivery (proved 1..3)
        delivery_count = int((props.headers or {}).get("x-delivery-count", 0))
        try:
            job = TranscodeJob.model_validate_json(body)
        except ValidationError:
            log.error("poison message: not a valid TranscodeJob, dead-lettering")
            metrics.JOBS.labels("poison").inc()
            # requeue=False goes straight to the DLX: retrying cannot fix a bad shape
            channel.basic_reject(tag, requeue=False)
            return

        ctx = {"video_id": job.video_id, "delivery_count": delivery_count}
        prefix = hls_prefix(job.tenant_id, job.video_id)

        # Idempotency: a duplicate message for a finished video does no work. The COMPLETED
        # event is sent again, so a status lost the first time still reaches the API.
        if self.storage.is_complete(HLS_BUCKET, prefix):
            log.info("already complete, skipping", extra=ctx)
            self.publish(
                job,
                JobStatus.COMPLETED,
                delivery_count,
                master_key=prefix + MASTER_PLAYLIST,
                thumbnail_key=prefix + THUMBNAIL_NAME,
                renditions=renditions_for(prefix),
            )
            channel.basic_ack(tag)
            metrics.JOBS.labels("skipped").inc()
            return

        queue_wait = max(0.0, (utc_now() - job.enqueued_at).total_seconds())
        if delivery_count == 0:
            metrics.QUEUE_WAIT.observe(queue_wait)
        self.publish(job, JobStatus.PROCESSING, delivery_count, queue_wait_seconds=queue_wait)
        log.info("job started", extra=ctx)
        metrics.BUSY.set(1)
        self.current = InFlight(job, tag, delivery_count, self.executor.submit(self.process, job))

    def process(self, job: TranscodeJob) -> JobOutput:
        """The job itself, on the background thread: download, probe, encode, upload."""
        video_id = str(job.video_id)
        prefix = hls_prefix(job.tenant_id, job.video_id)
        started = time.monotonic()
        scratch = Path(tempfile.mkdtemp(prefix=f"{video_id}-", dir=self.settings.scratch_dir))
        try:
            try:
                source = scratch / SOURCE_NAME
                out_dir = scratch / "hls"
                with stage("download", video_id):
                    self.storage.download(job.raw_bucket, job.raw_key, source)
                with stage("probe", video_id):
                    info = probe(source)
                encode_started = time.monotonic()
                with stage("transcode", video_id):
                    encode_hls(source, out_dir, info, scratch)
                with stage("thumbnail", video_id):
                    make_thumbnail(source, out_dir, info.duration_s, scratch)
                transcode_seconds = time.monotonic() - encode_started
                with stage("upload", video_id):
                    self.storage.upload_tree(out_dir, HLS_BUCKET, prefix)
            except Exception:
                self.compensate(job, prefix)
                raise
            return JobOutput(
                duration_s=info.duration_s,
                transcode_seconds=round(transcode_seconds, 3),
                job_seconds=round(time.monotonic() - started, 3),
            )
        finally:
            # Scratch is removed on success and failure alike; leaked sources fill the disk
            shutil.rmtree(scratch, ignore_errors=True)

    def compensate(self, job: TranscodeJob, prefix: str) -> None:
        """Compensation before retry (A2 §2.4): delete partial HLS output.

        Skipped if the master playlist exists: then another delivery of the same video
        finished, and its complete output must not be deleted by this failed one.
        """
        ctx = {"video_id": job.video_id}
        try:
            if self.storage.is_complete(HLS_BUCKET, prefix):
                log.warning("output already complete elsewhere; not deleting", extra=ctx)
                return
            removed = self.storage.delete_prefix(HLS_BUCKET, prefix)
            log.info("compensation: deleted %d partial objects", removed, extra=ctx)
        except Exception:
            # The original failure is what gets reported; a failed cleanup is logged
            log.exception("compensation failed", extra=ctx)

    def finish(self, inflight: InFlight) -> None:
        """Report the outcome, then settle the message. Runs on the main thread."""
        job, tag, count = inflight.job, inflight.delivery_tag, inflight.delivery_count
        assert self.jobs_ch is not None  # noqa: S101  # set in run() before consuming
        ctx = {"video_id": job.video_id, "delivery_count": count}
        exc = inflight.future.exception()
        prefix = hls_prefix(job.tenant_id, job.video_id)
        try:
            if exc is None:
                out = inflight.future.result()
                self.publish(
                    job,
                    JobStatus.COMPLETED,
                    count,
                    duration_s=out.duration_s,
                    transcode_seconds=out.transcode_seconds,
                    job_seconds=out.job_seconds,
                    master_key=prefix + MASTER_PLAYLIST,
                    thumbnail_key=prefix + THUMBNAIL_NAME,
                    renditions=renditions_for(prefix),
                )
                # THE ack point: output fully uploaded and COMPLETED confirmed by the broker.
                # A worker killed before this line leaves the job unacked, so it is redelivered.
                self.jobs_ch.basic_ack(tag)
                metrics.JOBS.labels("completed").inc()
                metrics.JOB_SECONDS.observe(out.job_seconds)
                log.info("job completed", extra=ctx | {"seconds": out.job_seconds})
            elif isinstance(exc, InvalidInput):
                # Deterministic: a corrupt or non-video upload fails the same way every time,
                # so it is FAILED at once and acked rather than burning three more attempts
                self.publish(
                    job, JobStatus.FAILED, count, error=f"{INVALID_INPUT_ERROR_PREFIX}{exc}"
                )
                self.jobs_ch.basic_ack(tag)
                metrics.JOBS.labels("invalid").inc()
                log.warning("job rejected by validation: %s", exc, extra=ctx)
            else:
                final = count >= JOBS_DELIVERY_LIMIT
                if final:
                    # Last delivery: the broker dead-letters it after this reject
                    self.publish(job, JobStatus.FAILED, count, error=str(exc))
                # reject, never nack: on RabbitMQ 4.3 only reject counts towards
                # x-delivery-limit, so nack would retry forever (verified on 4.3.8)
                self.jobs_ch.basic_reject(tag, requeue=True)
                outcome = "failed_final" if final else "failed_retry"
                metrics.JOBS.labels(outcome).inc()
                log.error("job failed (%s): %s", outcome, str(exc)[-500:], extra=ctx)
        finally:
            metrics.BUSY.set(0)

    def publish(
        self,
        job: TranscodeJob,
        status: JobStatus,
        delivery_count: int,
        **fields: object,
    ) -> None:
        """Publish a status event, persistent and confirmed. An unroutable or nacked publish
        raises, so the job is never acked on a status the API did not receive."""
        assert self.status_ch is not None  # noqa: S101  # set in run() before consuming
        error = fields.pop("error", None)
        event = StatusEvent.model_validate(
            {
                "video_id": job.video_id,
                "tenant_id": job.tenant_id,
                "status": status,
                "worker_id": self.settings.worker_id,
                "worker_version": self.settings.worker_version,
                "delivery_count": delivery_count,
                "error": str(error)[-MAX_ERROR_CHARS:] if error is not None else None,
                **fields,
            }
        )
        self.status_ch.basic_publish(
            STATUS_EXCHANGE,
            status_routing_key(status),
            event.model_dump_json().encode(),
            pika.BasicProperties(
                content_type="application/json",
                delivery_mode=pika.DeliveryMode.Persistent,
            ),
            mandatory=True,
        )


def ffmpeg_version() -> str:
    """First line of `ffmpeg -version`, logged so results can name the encoder build."""
    try:
        out = subprocess.run(  # noqa: S603  # fixed command, no user input
            [FFMPEG_BIN, "-version"], capture_output=True, text=True, timeout=10, check=False
        )
        return out.stdout.splitlines()[0] if out.stdout else "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable"


def clear_scratch(scratch_dir: Path) -> int:
    """Remove leftovers from a job killed mid-run (SIGKILL skips `finally`). Safe at start:
    this process owns the directory and holds no job yet."""
    scratch_dir.mkdir(parents=True, exist_ok=True)
    leftovers = list(scratch_dir.iterdir())
    for path in leftovers:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    return len(leftovers)


def main() -> int:
    configure_logging("worker")
    settings = Settings()  # type: ignore[call-arg]  # required fields come from the environment
    removed = clear_scratch(Path(settings.scratch_dir))
    if removed:
        log.warning("removed %d leftover scratch entries from a killed job", removed)
    worker = Worker(settings, Storage(settings))
    signal.signal(signal.SIGTERM, worker.request_stop)
    signal.signal(signal.SIGINT, worker.request_stop)
    metrics.BUILD.info({"version": settings.worker_version})
    metrics.init_series()
    serve(settings.metrics_port, worker.liveness)
    log.info(
        "worker starting: %s",
        ffmpeg_version(),
        extra={"worker_id": settings.worker_id, "worker_version": settings.worker_version},
    )
    worker.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
