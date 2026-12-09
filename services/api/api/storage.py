"""Object storage for the API: presigned uploads and video deletion (A2 §2.3, FR-2, FR-8).

Two S3 clients, each created once per process:
- the signer, configured with the gateway's public origin, because a SigV4 signature
  covers the Host the browser will send (proven: the gateway passes that Host on to RustFS);
- the internal client, for server-side calls on the Compose network.
"""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from starlette.concurrency import run_in_threadpool

from api.settings import get_settings
from shared.contracts.names import HLS_BUCKET, RAW_BUCKET

if TYPE_CHECKING:
    # Type stubs exist only in the devtools image, not at runtime
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_s3.type_defs import ObjectIdentifierTypeDef

# FR-2: presigned upload URL valid for 15 minutes
PRESIGN_TTL_S = 15 * 60
# FR-2: files up to 5 GB (binary GiB, the larger reading)
MAX_UPLOAD_BYTES = 5 * 1024**3
# S3 DeleteObjects accepts at most 1000 keys per request
DELETE_BATCH = 1000
# Every network call has a timeout; S3 calls retry with backoff (A2 §2.4)
_CONFIG = Config(
    signature_version="s3v4",
    s3={"addressing_style": "path"},
    connect_timeout=5,
    read_timeout=30,
    retries={"max_attempts": 3, "mode": "standard"},
)


def _client(endpoint: str) -> S3Client:
    s = get_settings()
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=s.rustfs_access_key,
        aws_secret_access_key=s.rustfs_secret_key,
        region_name=s.s3_region,
        config=_CONFIG,
    )


@lru_cache
def signer() -> S3Client:
    return _client(get_settings().s3_public_endpoint)


@lru_cache
def internal() -> S3Client:
    return _client(get_settings().s3_endpoint)


def presign_upload(key: str, size_bytes: int) -> str:
    """A PUT URL for exactly `size_bytes`. Content-Length is part of the signature, so a
    larger (or smaller) body is refused by storage itself (FR-2, CLAUDE §7.3).
    Local HMAC computation only: no network call, safe on the event loop."""
    return signer().generate_presigned_url(
        "put_object",
        Params={"Bucket": RAW_BUCKET, "Key": key, "ContentLength": size_bytes},
        ExpiresIn=PRESIGN_TTL_S,
    )


def _object_etag_sync(key: str) -> str | None:
    try:
        return internal().head_object(Bucket=RAW_BUCKET, Key=key)["ETag"]
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return None
        raise


async def raw_object_etag(key: str) -> str | None:
    """ETag of an uploaded original, or None if nothing was uploaded."""
    return await run_in_threadpool(_object_etag_sync, key)


def _delete_video_sync(raw_key: str | None, hls_prefix: str) -> int:
    client = internal()
    if raw_key:
        client.delete_object(Bucket=RAW_BUCKET, Key=raw_key)  # no error if already gone
    deleted = 0
    for page in client.get_paginator("list_objects_v2").paginate(
        Bucket=HLS_BUCKET, Prefix=hls_prefix
    ):
        keys: list[ObjectIdentifierTypeDef] = [
            {"Key": obj["Key"]} for obj in page.get("Contents", [])
        ]
        for i in range(0, len(keys), DELETE_BATCH):
            client.delete_objects(
                Bucket=HLS_BUCKET, Delete={"Objects": keys[i : i + DELETE_BATCH], "Quiet": True}
            )
            deleted += len(keys[i : i + DELETE_BATCH])
    return deleted


async def delete_video_objects(raw_key: str | None, hls_prefix: str) -> int:
    """Remove a video's original (if given) and all its HLS output; returns HLS objects deleted.
    Idempotent: deleting what is already gone succeeds. boto3 blocks, so it runs in a thread."""
    return await run_in_threadpool(_delete_video_sync, raw_key, hls_prefix)
