"""Message contract rules that other services rely on (idempotency, rolling updates)."""

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from shared.contracts.messages import JobStatus, StatusEvent, TranscodeJob, status_routing_key
from shared.contracts.names import STATUS_ROUTING_PATTERN


def job_payload() -> dict[str, object]:
    return {
        "schema_version": 1,
        "video_id": str(uuid.uuid4()),
        "tenant_id": str(uuid.uuid4()),
        "raw_bucket": "raw-uploads",
        "raw_key": "t/v/source",
        "etag": "abc123",
        "enqueued_at": datetime.now(UTC).isoformat(),
    }


def test_job_from_newer_producer_with_extra_field_still_parses() -> None:
    # Rolling update: a v1 consumer must accept a v1 message carrying a new optional field
    payload = job_payload() | {"priority": "high"}
    assert TranscodeJob.model_validate(payload).raw_key == "t/v/source"


def test_job_without_video_id_is_rejected() -> None:
    payload = job_payload()
    del payload["video_id"]
    with pytest.raises(ValidationError):
        TranscodeJob.model_validate(payload)


def test_job_with_unknown_schema_version_is_rejected() -> None:
    # A changed meaning bumps the version; an old consumer must refuse it, not guess
    with pytest.raises(ValidationError):
        TranscodeJob.model_validate(job_payload() | {"schema_version": 2})


@pytest.mark.parametrize("status", list(JobStatus))
def test_status_routing_keys_reach_the_api_queue(status: JobStatus) -> None:
    prefix = STATUS_ROUTING_PATTERN.removesuffix("#")
    assert status_routing_key(status).startswith(prefix)


def test_status_event_from_a_worker_without_version_still_parses() -> None:
    # Rolling update: v1 workers do not send worker_version; their events must still be read
    event = StatusEvent.model_validate(
        {
            "video_id": str(uuid.uuid4()),
            "tenant_id": str(uuid.uuid4()),
            "status": "COMPLETED",
            "worker_id": "abc",
        }
    )
    assert event.worker_version is None
