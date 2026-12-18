"""Test helper run INSIDE the api container (piped over stdin by conftest.in_api):
reaches what only the Compose network can reach. Never shipped in an image.

    python - claim '<UploadClaim json>'      -> ClaimResult json
    python - queued <video_id>
    python - status '<StatusEvent json>'     publishes to the status exchange
    python - dead_letter '<TranscodeJob json>' <reason>   copy straight to the API's queue
    python - minutes <tenant_id>             -> transcode minutes metered this month
    python - hls <prefix>                    -> json list of HLS object keys under it
    python - recover <minutes_ahead>         -> lost uploads recovered, clock shifted ahead
    python - playlink <tenant>/<video> <unix_expiry>  -> signed HLS path prefix (any expiry)
"""

import asyncio
import json
import os
import sys
import urllib.request
import uuid
from datetime import UTC, date, datetime, timedelta

import aio_pika
from sqlalchemy import select

from api.broker import Broker, amqp_url
from api.db import engine, sessions
from api.models import UsageRecord
from api.playback import video_base
from api.reconcile import recover_lost_uploads
from api.storage import internal as s3_internal
from shared.contracts.internal import CLAIM_PATH, QUEUED_PATH
from shared.contracts.messages import StatusEvent, status_routing_key, utc_now
from shared.contracts.names import API_DEAD_LETTER_QUEUE, HLS_BUCKET, STATUS_EXCHANGE

API = "http://127.0.0.1:8000"
TIMEOUT_S = 10


def internal(path: str, payload: dict[str, object]) -> str:
    req = urllib.request.Request(  # noqa: S310  # fixed local URL
        API + path,
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {os.environ['INTERNAL_API_TOKEN']}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:  # noqa: S310
        return str(resp.read().decode())


async def publish(
    exchange_name: str, routing_key: str, body: bytes, headers: dict[str, object]
) -> None:
    connection = await aio_pika.connect(amqp_url(), timeout=TIMEOUT_S)
    async with connection:
        channel = await connection.channel(publisher_confirms=True)
        exchange = (
            channel.default_exchange
            if not exchange_name
            else await channel.get_exchange(exchange_name, ensure=False)
        )
        await exchange.publish(
            aio_pika.Message(
                body,
                content_type="application/json",
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                headers=headers,  # type: ignore[arg-type]
            ),
            routing_key=routing_key,
        )


async def minutes(tenant_id: str) -> float:
    async with sessions()() as session:
        value = await session.scalar(
            select(UsageRecord.transcode_minutes).where(
                UsageRecord.tenant_id == tenant_id,
                UsageRecord.month == date.today().replace(day=1),
            )
        )
    await engine().dispose()
    return float(value or 0.0)


async def recover(minutes_ahead: int) -> int:
    """The reconciler's lost-upload pass as if `minutes_ahead` had passed. Publish-only
    broker: the live API's consumers keep consuming; this does not compete with them."""
    broker = Broker()
    broker.connection = await aio_pika.connect_robust(amqp_url(), timeout=TIMEOUT_S)
    broker.publish_channel = await broker.connection.channel(publisher_confirms=True)
    try:
        return await recover_lost_uploads(broker, now=utc_now() + timedelta(minutes=minutes_ahead))
    finally:
        await broker.connection.close()
        await engine().dispose()


def main() -> None:
    command, arg = sys.argv[1], sys.argv[2]
    if command == "claim":
        sys.stdout.write(internal(CLAIM_PATH, json.loads(arg)))
    elif command == "queued":
        internal(QUEUED_PATH, {"video_id": arg})
    elif command == "status":
        event = StatusEvent.model_validate_json(arg)
        asyncio.run(publish(STATUS_EXCHANGE, status_routing_key(event.status), arg.encode(), {}))
    elif command == "dead_letter":
        death = [{"reason": sys.argv[3], "queue": "video_transcode_queue", "count": 1}]
        asyncio.run(publish("", API_DEAD_LETTER_QUEUE, arg.encode(), {"x-death": death}))
    elif command == "hls":
        pages = (
            s3_internal().get_paginator("list_objects_v2").paginate(Bucket=HLS_BUCKET, Prefix=arg)
        )
        keys = [o["Key"] for page in pages for o in page.get("Contents", [])]
        sys.stdout.write(json.dumps(keys))
    elif command == "playlink":
        tenant_id, video_id = (uuid.UUID(part) for part in arg.split("/"))
        expires_at = datetime.fromtimestamp(int(sys.argv[3]), tz=UTC)
        sys.stdout.write(video_base(tenant_id, video_id, expires_at))
    elif command == "recover":
        sys.stdout.write(str(asyncio.run(recover(int(arg)))))
    elif command == "minutes":
        sys.stdout.write(str(asyncio.run(minutes(arg))))
    else:
        raise SystemExit(f"unknown command {command}")


if __name__ == "__main__":
    main()
