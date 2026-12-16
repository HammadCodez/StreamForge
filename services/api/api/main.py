"""FastAPI application: routes, health, metrics, background consumers."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, Histogram, generate_latest
from sqlalchemy import text

from api import reconcile
from api.broker import broker
from api.db import engine
from api.routes import admin_users, auth, internal, videos
from shared.logs import configure_logging

log = logging.getLogger("api")

API_PREFIX = "/api/v1"
# NFR-1: upload authorisation p95 < 150 ms, so the buckets are fine below that
LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.15, 0.25, 0.5, 1, 2.5, 5, 10)
REQUEST_SECONDS = Histogram(
    "streamforge_api_request_seconds",
    "API request latency by route template, method and status class",
    ["route", "method", "status"],
    buckets=LATENCY_BUCKETS,
)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    configure_logging("api")
    log.info("api starting")
    await broker.start()
    reconciler = asyncio.create_task(reconcile.run(broker))
    yield
    reconciler.cancel()
    with suppress(asyncio.CancelledError):
        await reconciler
    await broker.stop()
    await engine().dispose()


app = FastAPI(title="StreamForge API", lifespan=lifespan, docs_url=None, redoc_url=None)
app.include_router(auth.router, prefix=API_PREFIX)
app.include_router(admin_users.router, prefix=API_PREFIX)
app.include_router(videos.router, prefix=API_PREFIX)
# Internal routes have no /api/v1 prefix: Nginx routes only /api/, so they stay unreachable
app.include_router(internal.router)


def route_template(request: Request) -> str:
    """The matched route's path template (e.g. /api/v1/videos/{video_id}), so metric
    labels stay few instead of one per video id."""
    # Read after the route ran: the router records the route it matched in the scope.
    # The route's own path lacks its router prefix in this FastAPI version (included
    # routers are wrapped), so the template is rebuilt from the full path instead: each
    # segment equal to a path parameter's value becomes {name}.
    if request.scope.get("route") is None:
        return "unmatched"
    params: dict[str, object] = request.scope.get("path_params", {})
    by_value = {str(value): f"{{{name}}}" for name, value in params.items()}
    return "/".join(by_value.get(segment, segment) for segment in request.scope["path"].split("/"))


@app.middleware("http")
async def record_latency(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    started = time.perf_counter()
    response = await call_next(request)
    REQUEST_SECONDS.labels(
        route_template(request), request.method, f"{response.status_code // 100}xx"
    ).observe(time.perf_counter() - started)
    return response


@app.get("/health", include_in_schema=False)
async def health() -> PlainTextResponse:
    """Liveness: the process answers. Does not touch the database, so a Postgres blip does
    not get the API container restarted."""
    return PlainTextResponse("ok\n")


@app.get(f"{API_PREFIX}/health")
async def ready() -> JSONResponse:
    """Readiness through the gateway: the database answers."""
    try:
        async with engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        log.exception("readiness check failed")
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return JSONResponse({"status": "ok"})


@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    """Prometheus scrape target. Internal network only: the gateway routes /api/ alone."""
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
