"""Event-bridge: RustFS s3:ObjectCreated webhook -> claim via the API -> publish one job.

Stateless (A2 Table 1). The dedup decision is the API's (its video row is the store,
decisions 2026-12-09): only the first claim of a PENDING video is told to publish, so a
webhook delivered twice, or replayed by RustFS after an outage, still makes one job (FR-3).
"""

import logging
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

import aio_pika
import httpx
from aio_pika.abc import AbstractChannel, AbstractRobustConnection
from fastapi import Depends, FastAPI, HTTPException, Response, status
from fastapi.responses import PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel

from bridge.settings import get_settings
from bridge.webhook import WebhookBody, claims
from shared.contracts.internal import (
    CLAIM_PATH,
    QUEUED_PATH,
    ClaimAction,
    ClaimResult,
    QueuedNotice,
    UploadClaim,
)
from shared.contracts.messages import TranscodeJob
from shared.contracts.names import JOBS_EXCHANGE, JOBS_ROUTING_KEY
from shared.logs import configure_logging

log = logging.getLogger("bridge")

# Every outbound call has a timeout (A2 §2.4); RustFS redelivers if we answer 503
API_TIMEOUT_S = 5.0
CONNECT_TIMEOUT_S = 10
PUBLISH_TIMEOUT_S = 10

EVENTS = Counter(
    "streamforge_bridge_events_total", "Upload events handled, by outcome", ["outcome"]
)
CLAIM_TO_CONFIRM = Histogram(
    "streamforge_bridge_publish_seconds",
    "From receiving the event to the broker confirming the job",
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)


class State:
    """Connections created once per process and reused (CLAUDE §6.6)."""

    connection: AbstractRobustConnection
    channel: AbstractChannel
    api: httpx.AsyncClient


state = State()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    configure_logging("event-bridge")
    # httpx logs every request at INFO; internal URLs only, but noise beside the event logs
    logging.getLogger("httpx").setLevel(logging.WARNING)
    s = get_settings()
    state.connection = await aio_pika.connect_robust(
        f"amqp://{s.rabbitmq_default_user}:{s.rabbitmq_default_pass}"
        f"@{s.rabbitmq_host}:{s.rabbitmq_port}/",
        timeout=CONNECT_TIMEOUT_S,
    )
    # Publisher confirms: a job counts as sent only once the broker has stored it
    state.channel = await state.connection.channel(publisher_confirms=True)
    state.api = httpx.AsyncClient(
        base_url=s.api_url,
        timeout=API_TIMEOUT_S,
        headers={"Authorization": f"Bearer {s.internal_api_token}"},
    )
    log.info("event-bridge ready")
    yield
    await state.api.aclose()
    await state.connection.close()


app = FastAPI(title="StreamForge event-bridge", lifespan=lifespan, docs_url=None, redoc_url=None)
_bearer = HTTPBearer(auto_error=False)


async def from_rustfs(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    """CLAUDE §7.2: only RustFS, holding the shared token, can trigger a job."""
    expected = get_settings().rustfs_webhook_token.encode()
    if credentials is None or not secrets.compare_digest(
        credentials.credentials.encode(), expected
    ):
        EVENTS.labels("unauthorised").inc()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED)


@app.head("/")
async def probe() -> Response:
    """RustFS sends HEAD to the endpoint's origin before delivering (seen 6 times per start)."""
    return Response()


@app.get("/health")
async def health() -> PlainTextResponse:
    return PlainTextResponse("ok\n")


@app.get("/metrics")
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


class RecordResult(BaseModel):
    key: str
    action: ClaimAction


class EventsResponse(BaseModel):
    results: list[RecordResult]


async def publish(job: TranscodeJob) -> None:
    exchange = await state.channel.get_exchange(JOBS_EXCHANGE, ensure=False)
    await exchange.publish(
        aio_pika.Message(
            job.model_dump_json().encode(),
            content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
        ),
        routing_key=JOBS_ROUTING_KEY,
        # Unroutable (queue missing) fails loudly instead of vanishing
        mandatory=True,
        timeout=PUBLISH_TIMEOUT_S,
    )


async def handle(claim: UploadClaim, started: float) -> ClaimAction:
    resp = await state.api.post(CLAIM_PATH, json=claim.model_dump(mode="json"))
    resp.raise_for_status()
    result = ClaimResult.model_validate(resp.json())
    if result.action != ClaimAction.PUBLISH or result.job is None:
        # Idempotency: a repeated or replayed event, or a deleted video. Nothing to send
        return result.action
    ctx = {"video_id": str(result.job.video_id), "tenant_id": str(result.job.tenant_id)}
    await publish(result.job)
    CLAIM_TO_CONFIRM.observe(time.perf_counter() - started)
    log.info("job published", extra=ctx)
    try:
        queued = await state.api.post(
            QUEUED_PATH, json=QueuedNotice(video_id=result.job.video_id).model_dump(mode="json")
        )
        queued.raise_for_status()
    except httpx.HTTPError:
        # Not fatal: the job is in the queue; the worker's PROCESSING event moves the
        # video forward anyway. Answering 503 here would only replay a duplicate claim
        log.warning("could not report queued", extra=ctx)
    return ClaimAction.PUBLISH


@app.post("/events", response_model=EventsResponse, dependencies=[Depends(from_rustfs)])
async def events(body: WebhookBody) -> EventsResponse:
    """One webhook delivery. Any failure to claim or publish answers 503, so RustFS
    delivers it again; a video claimed but not published is republished by the API's
    reconciliation after 10 minutes (A2 §2.5)."""
    started = time.perf_counter()
    results: list[RecordResult] = []
    for claim in claims(body):
        try:
            action = await handle(claim, started)
        except (httpx.HTTPError, aio_pika.exceptions.AMQPError, TimeoutError):
            EVENTS.labels("error").inc()
            log.exception("upload event not processed; asking RustFS to redeliver")
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE) from None
        EVENTS.labels(action.value).inc()
        log.info("upload event %s", action.value)
        results.append(RecordResult(key=claim.key, action=action))
    return EventsResponse(results=results)
