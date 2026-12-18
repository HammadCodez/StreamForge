"""The RustFS s3:ObjectCreated webhook body, as observed on RustFS 1.0.7 (decisions 2026-12-07).

Only the fields the bridge uses are modelled; everything else (including userIdentity,
which carries an access key id) is ignored and never logged.
"""

from urllib.parse import unquote_plus

from pydantic import BaseModel, ConfigDict, Field

from shared.contracts.internal import UploadClaim

CREATED_PREFIX = "s3:ObjectCreated:"


class _Loose(BaseModel):
    model_config = ConfigDict(extra="ignore")


class S3Bucket(_Loose):
    name: str


class S3Object(_Loose):
    # URL-encoded in the webhook ("%2F" for "/"): decoded before use
    key: str
    size: int = 0
    # Unquoted in the webhook, quoted in S3 HEAD: compared without quotes everywhere
    etag: str = Field(default="", alias="eTag")


class S3Entity(_Loose):
    bucket: S3Bucket
    object: S3Object


class Record(_Loose):
    event_name: str = Field(alias="eventName")
    s3: S3Entity


class WebhookBody(_Loose):
    records: list[Record] = Field(default_factory=list, alias="Records")


def claims(body: WebhookBody) -> list[UploadClaim]:
    """One claim per object-created record; other event types are not ours."""
    return [
        UploadClaim(
            bucket=r.s3.bucket.name,
            key=unquote_plus(r.s3.object.key),
            etag=r.s3.object.etag.strip().strip('"'),
            size_bytes=r.s3.object.size,
        )
        for r in body.records
        if r.event_name.startswith(CREATED_PREFIX)
    ]
