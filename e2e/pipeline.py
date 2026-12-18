"""Helpers for end-to-end checks against the running Compose stack.

Runs inside the Compose network (RabbitMQ and RustFS are not published to the host):
    docker compose run --rm e2e
These helpers drive the worker directly: upload a raw object, then publish the
TranscodeJob the event-bridge would publish (no API video row exists, so the API ignores
these jobs' status events).
"""

from __future__ import annotations

import os
import time
import urllib.request
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import boto3
import pika
from botocore.client import Config

from shared.contracts.messages import (
    StatusEvent,
    TranscodeJob,
    hls_prefix,
    utc_now,
)
from shared.contracts.messages import (
    raw_key as default_raw_key,
)
from shared.contracts.names import (
    DLQ_QUEUE,
    E2E_STATUS_TAP_EXPIRES_MS,
    E2E_STATUS_TAP_QUEUE,
    HLS_BUCKET,
    JOBS_EXCHANGE,
    JOBS_ROUTING_KEY,
    RAW_BUCKET,
    STATUS_EXCHANGE,
    STATUS_ROUTING_PATTERN,
)

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

WORKER_METRICS_URL = os.environ.get("WORKER_METRICS_URL", "http://worker:9100/metrics")
POLL_INTERVAL_S = 1.0
# Connection retries for a broker slowed by a load run (see amqp())
AMQP_CONNECT_ATTEMPTS = 5
AMQP_RETRY_DELAY_S = 2.0
AMQP_STACK_TIMEOUT_S = 30.0


def s3() -> S3Client:
    return boto3.client(
        "s3",
        endpoint_url=os.environ.get("S3_ENDPOINT", "http://rustfs:9000"),
        aws_access_key_id=os.environ["RUSTFS_ACCESS_KEY"],
        aws_secret_access_key=os.environ["RUSTFS_SECRET_KEY"],
        region_name="us-east-1",
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


@contextmanager
def amqp() -> Iterator[pika.adapters.blocking_connection.BlockingChannel]:
    params = pika.ConnectionParameters(
        host=os.environ.get("RABBITMQ_HOST", "rabbitmq"),
        credentials=pika.PlainCredentials(
            os.environ["RABBITMQ_DEFAULT_USER"], os.environ["RABBITMQ_DEFAULT_PASS"]
        ),
        # A broker starved of CPU during a load run can miss one handshake; pika's default
        # is a single attempt, which aborted a whole measured run (2026-12-17)
        connection_attempts=AMQP_CONNECT_ATTEMPTS,
        retry_delay=AMQP_RETRY_DELAY_S,
        stack_timeout=AMQP_STACK_TIMEOUT_S,
    )
    connection = pika.BlockingConnection(params)
    try:
        yield connection.channel()
    finally:
        connection.close()


def new_job(raw_key: str | None = None) -> TranscodeJob:
    """A job for a fresh tenant/video pair. raw_key defaults to the layout the API will use."""
    tenant_id, video_id = uuid.uuid4(), uuid.uuid4()
    return TranscodeJob(
        video_id=video_id,
        tenant_id=tenant_id,
        raw_bucket=RAW_BUCKET,
        raw_key=raw_key or default_raw_key(tenant_id, video_id),
        etag="e2e",
        enqueued_at=utc_now(),
    )


def upload_raw(job: TranscodeJob, data: Path | bytes) -> None:
    client = s3()
    if isinstance(data, Path):
        client.upload_file(str(data), job.raw_bucket, job.raw_key)
    else:
        client.put_object(Bucket=job.raw_bucket, Key=job.raw_key, Body=data)


def publish(job: TranscodeJob) -> None:
    """Publish the job as the event-bridge will: persistent, confirmed, routed.

    enqueued_at is stamped here, after the upload, so queue wait excludes upload time.
    """
    job = job.model_copy(update={"enqueued_at": utc_now()})
    with amqp() as channel:
        # The tap exists before the job does, so none of its status events are missed
        declare_tap(channel)
        channel.confirm_delivery()
        channel.basic_publish(
            JOBS_EXCHANGE,
            JOBS_ROUTING_KEY,
            job.model_dump_json().encode(),
            pika.BasicProperties(content_type="application/json", delivery_mode=2),
            mandatory=True,
        )


def declare_tap(channel: pika.adapters.blocking_connection.BlockingChannel) -> None:
    """The e2e copy of the status stream: its own queue on the topic exchange. The API keeps
    consuming its queue; reading that one here would take the API's events (and lose ours)."""
    # Durable: RabbitMQ 4 refuses transient non-exclusive queues; x-expires removes it
    channel.queue_declare(
        E2E_STATUS_TAP_QUEUE, durable=True, arguments={"x-expires": E2E_STATUS_TAP_EXPIRES_MS}
    )
    channel.queue_bind(E2E_STATUS_TAP_QUEUE, STATUS_EXCHANGE, STATUS_ROUTING_PATTERN)


def drain_all() -> list[StatusEvent]:
    """Take every status event waiting in the e2e tap. Only one e2e run at a time: a second
    one would take the first one's events."""
    events: list[StatusEvent] = []
    with amqp() as channel:
        declare_tap(channel)
        while True:
            method, _props, body = channel.basic_get(E2E_STATUS_TAP_QUEUE, auto_ack=True)
            if method is None:
                return events
            events.append(StatusEvent.model_validate_json(body))


def drain_status(video_id: uuid.UUID, into: list[StatusEvent]) -> None:
    """Move this video's status events into `into`; other videos' events (leftovers from
    earlier runs) are dropped."""
    into.extend(e for e in drain_all() if e.video_id == video_id)


def wait_for_status(video_id: uuid.UUID, terminal: str, timeout_s: float) -> list[StatusEvent]:
    """Collect this video's events until one has the terminal status, or fail."""
    events: list[StatusEvent] = []
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        drain_status(video_id, events)
        if any(e.status == terminal for e in events):
            return events
        time.sleep(POLL_INTERVAL_S)
    raise TimeoutError(f"no {terminal} for {video_id} in {timeout_s}s; saw {events}")


# The worker publishes FAILED just before its final reject, so the DLQ lags by a moment
DLQ_SETTLE_S = 5


def take_from_dlq(video_id: uuid.UUID, settle_s: float = DLQ_SETTLE_S) -> TranscodeJob | None:
    """Remove and return this video's job from the dead-letter queue, if it arrives."""
    deadline = time.monotonic() + settle_s
    while True:
        with amqp() as channel:
            others = []
            found = None
            while True:
                method, _props, body = channel.basic_get(DLQ_QUEUE, auto_ack=False)
                if method is None:
                    break
                job = TranscodeJob.model_validate_json(body)
                if job.video_id == video_id:
                    channel.basic_ack(method.delivery_tag)
                    found = job
                    break
                others.append(method.delivery_tag)
            # Unrelated dead letters go back with nack: on RabbitMQ 4.3 nack-requeue does not
            # count towards a delivery limit, whereas reject or a closed channel would
            for tag in others:
                channel.basic_nack(tag, requeue=True)
        if found is not None or time.monotonic() >= deadline:
            return found
        time.sleep(POLL_INTERVAL_S)


def hls_keys(job: TranscodeJob) -> list[str]:
    client = s3()
    prefix = hls_prefix(job.tenant_id, job.video_id)
    pages = client.get_paginator("list_objects_v2").paginate(Bucket=HLS_BUCKET, Prefix=prefix)
    return [o["Key"] for page in pages for o in page.get("Contents", []) if "Key" in o]


def cleanup(job: TranscodeJob) -> None:
    """Delete everything a check created: raw object and HLS output."""
    client = s3()
    client.delete_object(Bucket=job.raw_bucket, Key=job.raw_key)
    for key in hls_keys(job):
        client.delete_object(Bucket=HLS_BUCKET, Key=key)


def worker_metric(name: str, labels: str) -> float:
    """Read one sample from the worker's /metrics (a single worker must be running)."""
    with urllib.request.urlopen(WORKER_METRICS_URL, timeout=5) as resp:  # noqa: S310
        text = resp.read().decode()
    wanted = f"{name}{{{labels}}}"
    for line in text.splitlines():
        if line.startswith(wanted + " "):
            return float(line.split()[-1])
    return 0.0
