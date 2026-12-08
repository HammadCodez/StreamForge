"""Structured JSON logs, one object per line, with video_id as the correlation id."""

import json
import logging
import sys
from datetime import UTC, datetime

# Extra fields copied into the JSON line when a log call passes them via `extra=`.
# An allowlist, so a stray object (a whole message, a credential) is never serialised.
CONTEXT_FIELDS = (
    "video_id",
    "tenant_id",
    "user_id",
    "worker_id",
    "worker_version",
    "container",
    "from_version",
    "to_version",
    "delivery_count",
    "stage",
    "seconds",
    "outcome",
    "status",
    # autoscaler scale events
    "direction",
    "reason",
    "queue_ready",
    "queue_unacked",
    "workers_before",
    "workers_after",
)


class JsonFormatter(logging.Formatter):
    """Render a record as one JSON object."""

    def __init__(self, service: str) -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "service": self.service,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for field in CONTEXT_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                line[field] = value if isinstance(value, int | float) else str(value)
        if record.exc_info:
            line["exc"] = self.formatException(record.exc_info)
        return json.dumps(line)


def configure_logging(service: str, level: int = logging.INFO) -> None:
    """Send JSON lines to stdout for every logger; quiet the chatty libraries."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for noisy in ("pika", "botocore", "boto3", "s3transfer", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
