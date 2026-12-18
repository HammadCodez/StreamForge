"""Names shared by every service: buckets, exchanges, queues, routing keys.

Defined once here. infra/rabbitmq/init/broker_init.py declares the RabbitMQ
topology from these values; services declare passively and never redefine them.
"""

from typing import Final

# Object storage buckets (A2 §2.3)
RAW_BUCKET: Final = "raw-uploads"
HLS_BUCKET: Final = "transcoded-streams"

# Files the worker writes under a video's HLS prefix; the API links players to them
MASTER_PLAYLIST: Final = "master.m3u8"
THUMBNAIL_NAME: Final = "thumbnail.jpg"

# Jobs: event-bridge publishes, workers consume (A2 §2.4)
JOBS_EXCHANGE: Final = "streamforge.jobs"
JOBS_QUEUE: Final = "video_transcode_queue"
JOBS_ROUTING_KEY: Final = "video.transcode"

# A job redelivered past this many times is dead-lettered (FR-6)
JOBS_DELIVERY_LIMIT: Final = 3

# Dead letters
DLX_EXCHANGE: Final = "streamforge.dlx"
DLQ_QUEUE: Final = "video_transcode_dlq"
# The API's own copy of every dead letter (the DLX is a fanout). A worker killed on its
# last delivery publishes no FAILED event; this copy is how the API still marks the video
# FAILED, while the DLQ above keeps the message for operators and the DLQ panel.
API_DEAD_LETTER_QUEUE: Final = "api_dead_letters"

# Status events: workers publish, the API consumes and records (database per service)
STATUS_EXCHANGE: Final = "streamforge.status"
STATUS_QUEUE: Final = "api_status_events"
STATUS_ROUTING_PATTERN: Final = "video.status.#"
# Test harness only (e2e/), not part of the topology broker-init declares: a copy of every
# status event, so the worker e2e tests observe events without taking them from the API
E2E_STATUS_TAP_QUEUE: Final = "e2e_status_tap"
# Removed by the broker 10 minutes after the e2e run last used it
E2E_STATUS_TAP_EXPIRES_MS: Final = 10 * 60 * 1000

# Queue arguments. A queue redeclared with different arguments is refused by the
# broker, so every declaration must use these exact dicts.
QUORUM: Final[dict[str, object]] = {"x-queue-type": "quorum"}
JOBS_QUEUE_ARGUMENTS: Final[dict[str, object]] = {
    **QUORUM,
    "x-delivery-limit": JOBS_DELIVERY_LIMIT,
    "x-dead-letter-exchange": DLX_EXCHANGE,
    # at-least-once: the dead letter is confirmed by the DLQ before it leaves the job queue
    "x-dead-letter-strategy": "at-least-once",
    # at-least-once dead-lettering requires reject-publish overflow
    "x-overflow": "reject-publish",
}
