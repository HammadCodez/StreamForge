"""Object storage for the worker: read the raw upload, write HLS output, undo partial output."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from shared.contracts.names import MASTER_PLAYLIST
from worker.settings import Settings
from worker.transcode import SourceMissing

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_s3.type_defs import ObjectIdentifierTypeDef

log = logging.getLogger("worker.storage")

# S3 calls retry with backoff (A2 §2.4); every call has a timeout
S3_MAX_ATTEMPTS = 5
S3_CONNECT_TIMEOUT_S = 5
S3_READ_TIMEOUT_S = 60
DELETE_BATCH = 1000  # S3 DeleteObjects limit per request

NOT_FOUND_CODES = ("404", "NoSuchKey", "NotFound")


def _is_not_found(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code") in NOT_FOUND_CODES


CONTENT_TYPES = {
    ".m3u8": "application/vnd.apple.mpegurl",
    ".ts": "video/mp2t",
    ".jpg": "image/jpeg",
}


class Storage:
    """One boto3 client per process, reused for every job."""

    def __init__(self, settings: Settings) -> None:
        self.s3: S3Client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint,
            aws_access_key_id=settings.rustfs_access_key,
            aws_secret_access_key=settings.rustfs_secret_key,
            region_name=settings.s3_region,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                retries={"mode": "adaptive", "max_attempts": S3_MAX_ATTEMPTS},
                connect_timeout=S3_CONNECT_TIMEOUT_S,
                read_timeout=S3_READ_TIMEOUT_S,
            ),
        )

    def download(self, bucket: str, key: str, dest: Path) -> None:
        """Stream the object to disk; a 5 GB upload never sits in memory."""
        try:
            self.s3.download_file(bucket, key, str(dest))
        except ClientError as exc:
            # A missing key in a bucket that exists will never appear (the video was deleted,
            # D6): fail at once as invalid input instead of four deliveries and the DLQ.
            # HEAD gives the same 404 for a missing bucket, which is a deployment fault that a
            # retry can outlast, so that case (and any head_bucket error) is still retried.
            if _is_not_found(exc) and self._bucket_exists(bucket):
                raise SourceMissing("raw upload not found") from exc
            raise

    def _bucket_exists(self, bucket: str) -> bool:
        try:
            self.s3.head_bucket(Bucket=bucket)
        except ClientError:
            return False
        return True

    def exists(self, bucket: str, key: str) -> bool:
        try:
            self.s3.head_object(Bucket=bucket, Key=key)
        except ClientError as exc:
            if _is_not_found(exc):
                return False
            raise
        return True

    def is_complete(self, bucket: str, prefix: str) -> bool:
        """Idempotency check: the master playlist is uploaded last, so it marks finished output."""
        return self.exists(bucket, prefix + MASTER_PLAYLIST)

    def upload_tree(self, local_dir: Path, bucket: str, prefix: str) -> list[str]:
        """Upload every file under local_dir; the master playlist goes last (completion marker)."""
        files = sorted(p for p in local_dir.rglob("*") if p.is_file())
        master = local_dir / MASTER_PLAYLIST
        ordered = [p for p in files if p != master] + ([master] if master in files else [])
        keys = []
        for path in ordered:
            key = prefix + path.relative_to(local_dir).as_posix()
            extra = {"ContentType": CONTENT_TYPES.get(path.suffix, "application/octet-stream")}
            self.s3.upload_file(str(path), bucket, key, ExtraArgs=extra)
            keys.append(key)
        return keys

    def delete_prefix(self, bucket: str, prefix: str) -> int:
        """Compensation: remove partial output so a retry starts clean (A2 §2.4 saga)."""
        deleted = 0
        paginator = self.s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            keys: list[ObjectIdentifierTypeDef] = [
                {"Key": obj["Key"]} for obj in page.get("Contents", []) if "Key" in obj
            ]
            for start in range(0, len(keys), DELETE_BATCH):
                batch = keys[start : start + DELETE_BATCH]
                self.s3.delete_objects(Bucket=bucket, Delete={"Objects": batch, "Quiet": True})
                deleted += len(batch)
        return deleted
