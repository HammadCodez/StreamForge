"""THROWAWAY spike receiver: prints RustFS webhook deliveries.

Proves the s3:ObjectCreated webhook fires and shows the real body shape.
Deleted when the event-bridge service lands. Standard library only.
"""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

EXPECTED = f"Bearer {os.environ.get('WEBHOOK_TOKEN', '')}"


class Handler(BaseHTTPRequestHandler):
    def do_HEAD(self) -> None:
        # RustFS probes the endpoint origin with HEAD before delivering
        self.send_response(200)
        self.end_headers()

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        authorised = self.headers.get("Authorization", "") == EXPECTED
        try:
            parsed: object = json.loads(body)
        except json.JSONDecodeError:
            parsed = body.decode(errors="replace")
        # The Authorization value itself is never printed
        sys.stdout.write(
            json.dumps({"path": self.path, "authorised": authorised, "body": parsed}) + "\n"
        )
        sys.stdout.flush()
        self.send_response(200 if authorised else 401)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        sys.stderr.write("%s\n" % (format % args))


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8001), Handler).serve_forever()  # noqa: S104 - container-internal
