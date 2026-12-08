"""/metrics and /health for every Python service, served from a daemon thread."""

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from prometheus_client import CONTENT_TYPE_LATEST, generate_latest


class Liveness:
    """The service's main loop calls tick(); /health fails once it stops ticking."""

    def __init__(self, stale_after_s: float) -> None:
        self.stale_after_s = stale_after_s
        self._last = time.monotonic()

    def tick(self) -> None:
        self._last = time.monotonic()

    def alive(self) -> bool:
        return time.monotonic() - self._last < self.stale_after_s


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
            return  # scrapes every few seconds would drown the service's own logs

    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)  # noqa: S104  # container network only
    threading.Thread(target=server.serve_forever, name="metrics", daemon=True).start()
