"""Prometheus metrics and the /health endpoint, served from a daemon thread."""

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

# Job durations on a laptop range from seconds (short clip) to tens of minutes
STAGE_BUCKETS = (1, 2, 5, 10, 30, 60, 120, 300, 600, 1200, 1800, 3600)
WAIT_BUCKETS = (0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800)
# The main loop ticks about once a second; this long without a tick means it is stuck
LIVENESS_STALE_S = 60

JOBS = Counter("streamforge_worker_jobs_total", "Jobs handled, by outcome", ["outcome"])
STAGE_SECONDS = Histogram(
    "streamforge_worker_stage_seconds", "Time per job stage", ["stage"], buckets=STAGE_BUCKETS
)
QUEUE_WAIT = Histogram(
    "streamforge_worker_queue_wait_seconds",
    "Enqueue to worker start",
    buckets=WAIT_BUCKETS,
)
BUSY = Gauge("streamforge_worker_busy", "1 while a job is running")


class Liveness:
    """The consumer loop calls tick(); /health fails if it stops."""

    def __init__(self) -> None:
        self._last = time.monotonic()

    def tick(self) -> None:
        self._last = time.monotonic()

    def alive(self) -> bool:
        return time.monotonic() - self._last < LIVENESS_STALE_S


def serve(port: int, liveness: Liveness) -> None:
    """Start /metrics and /health on the internal network."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802  # name fixed by http.server
            if self.path == "/metrics":
                body, status, ctype = generate_latest(), 200, CONTENT_TYPE_LATEST
            elif self.path == "/health":
                ok = liveness.alive()
                body, status, ctype = (
                    (b"ok" if ok else b"stale"),
                    (200 if ok else 503),
                    "text/plain",
                )
            else:
                body, status, ctype = b"not found", 404, "text/plain"
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return  # scrapes every few seconds would drown the job logs

    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)  # noqa: S104  # container network only
    threading.Thread(target=server.serve_forever, name="metrics", daemon=True).start()
