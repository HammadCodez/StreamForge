"""One-shot storage setup: create buckets and attach the upload notification rule.

Idempotent: safe to run on every `docker compose up`. Runs after RustFS is healthy.
"""

from __future__ import annotations

import logging
import os
import sys
from typing import TYPE_CHECKING

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from shared.contracts.names import HLS_BUCKET, RAW_BUCKET

if TYPE_CHECKING:
    # Type stubs only; not installed in the runtime image
    from mypy_boto3_s3 import S3Client

log = logging.getLogger("storage-init")

# Abandoned multipart uploads are removed after this many days (A2 §2.3: 24 hours)
ABORT_MULTIPART_AFTER_DAYS = 1


def s3_client() -> S3Client:
    """S3 client pointed at RustFS, never at AWS."""
    return boto3.client(
        "s3",
        endpoint_url=os.environ["S3_ENDPOINT"],
        aws_access_key_id=os.environ["RUSTFS_ACCESS_KEY"],
        aws_secret_access_key=os.environ["RUSTFS_SECRET_KEY"],
        region_name=os.environ.get("S3_REGION", "us-east-1"),
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def ensure_bucket(s3: S3Client, name: str) -> None:
    """Create the bucket if it does not exist yet."""
    try:
        s3.head_bucket(Bucket=name)
        log.info("bucket exists: %s", name)
    except ClientError:
        s3.create_bucket(Bucket=name)
        log.info("bucket created: %s", name)


def ensure_multipart_cleanup(s3: S3Client, name: str) -> None:
    """Lifecycle rule: abort incomplete multipart uploads after a day."""
    try:
        s3.put_bucket_lifecycle_configuration(
            Bucket=name,
            LifecycleConfiguration={
                "Rules": [
                    {
                        "ID": "abort-incomplete-multipart",
                        "Status": "Enabled",
                        "Filter": {"Prefix": ""},
                        "AbortIncompleteMultipartUpload": {
                            "DaysAfterInitiation": ABORT_MULTIPART_AFTER_DAYS
                        },
                    }
                ]
            },
        )
        log.info("lifecycle rule set: %s", name)
    except ClientError as exc:
        # Not fatal for the pipeline; recorded so the gap is visible
        log.warning("lifecycle rule rejected on %s: %s", name, exc)


def ensure_upload_notification(s3: S3Client, queue_arn: str) -> None:
    """Send s3:ObjectCreated:Put on raw-uploads to the webhook target.

    PutBucketNotificationConfiguration replaces the whole config, so re-running
    is idempotent.
    """
    s3.put_bucket_notification_configuration(
        Bucket=RAW_BUCKET,
        NotificationConfiguration={
            "QueueConfigurations": [
                {
                    "Id": "raw-upload-created",
                    "QueueArn": queue_arn,
                    "Events": ["s3:ObjectCreated:Put"],
                }
            ]
        },
    )
    log.info("notification attached on %s -> %s", RAW_BUCKET, queue_arn)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    s3 = s3_client()
    for bucket in (RAW_BUCKET, HLS_BUCKET):
        ensure_bucket(s3, bucket)
    ensure_multipart_cleanup(s3, RAW_BUCKET)

    queue_arn = os.environ.get("WEBHOOK_QUEUE_ARN", "")
    if queue_arn:
        ensure_upload_notification(s3, queue_arn)
    else:
        log.warning("WEBHOOK_QUEUE_ARN not set: no upload notification attached")
    return 0


if __name__ == "__main__":
    sys.exit(main())
