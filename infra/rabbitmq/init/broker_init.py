"""One-shot broker setup: declare exchanges, queues and bindings (A2 §2.4).

Idempotent: redeclaring with identical arguments is a no-op. Runs after RabbitMQ
is healthy, before any service that publishes or consumes.
"""

import logging
import os
import sys

import pika

from shared.contracts.names import (
    API_DEAD_LETTER_QUEUE,
    DLQ_QUEUE,
    DLX_EXCHANGE,
    JOBS_EXCHANGE,
    JOBS_QUEUE,
    JOBS_QUEUE_ARGUMENTS,
    JOBS_ROUTING_KEY,
    QUORUM,
    STATUS_EXCHANGE,
    STATUS_QUEUE,
    STATUS_ROUTING_PATTERN,
)

log = logging.getLogger("broker-init")

# Seconds to wait for the TCP connection; the broker is already healthy
CONNECT_TIMEOUT_S = 10


def declare_topology(channel: pika.adapters.blocking_connection.BlockingChannel) -> None:
    """Declare everything the pipeline needs. All durable."""
    channel.exchange_declare(JOBS_EXCHANGE, exchange_type="direct", durable=True)
    channel.exchange_declare(STATUS_EXCHANGE, exchange_type="topic", durable=True)
    channel.exchange_declare(DLX_EXCHANGE, exchange_type="fanout", durable=True)

    # DLQ first, so the job queue's dead-letter target exists before jobs can fail
    channel.queue_declare(DLQ_QUEUE, durable=True, arguments=dict(QUORUM))
    channel.queue_bind(DLQ_QUEUE, DLX_EXCHANGE)
    channel.queue_declare(API_DEAD_LETTER_QUEUE, durable=True, arguments=dict(QUORUM))
    channel.queue_bind(API_DEAD_LETTER_QUEUE, DLX_EXCHANGE)

    channel.queue_declare(JOBS_QUEUE, durable=True, arguments=dict(JOBS_QUEUE_ARGUMENTS))
    channel.queue_bind(JOBS_QUEUE, JOBS_EXCHANGE, routing_key=JOBS_ROUTING_KEY)

    channel.queue_declare(STATUS_QUEUE, durable=True, arguments=dict(QUORUM))
    channel.queue_bind(STATUS_QUEUE, STATUS_EXCHANGE, routing_key=STATUS_ROUTING_PATTERN)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("pika").setLevel(logging.WARNING)
    params = pika.ConnectionParameters(
        host=os.environ.get("RABBITMQ_HOST", "rabbitmq"),
        credentials=pika.PlainCredentials(
            os.environ["RABBITMQ_DEFAULT_USER"], os.environ["RABBITMQ_DEFAULT_PASS"]
        ),
        socket_timeout=CONNECT_TIMEOUT_S,
    )
    connection = pika.BlockingConnection(params)
    try:
        declare_topology(connection.channel())
        log.info("topology declared: %s, %s, %s", JOBS_QUEUE, DLQ_QUEUE, STATUS_QUEUE)
    finally:
        connection.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
