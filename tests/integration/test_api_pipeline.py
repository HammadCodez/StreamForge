"""The API's side of the pipeline, against the live stack.

Behaviour under test: FR-3 (one job per uploaded object), CLAUDE §4 (forward-only state
machine; a COMPLETED video is never reprocessed or reverted), FR-6 (a dead-lettered job
leaves its video FAILED and retryable), D5 (manual retry). Until the event-bridge exists,
the tests play its part through the API's internal routes.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Iterator

import pytest
import requests

from shared.contracts.messages import JobStatus, Rendition, StatusEvent
from tests.integration.conftest import HTTP_TIMEOUT_S, Account, call, in_api

pytestmark = pytest.mark.integration

RAW_BUCKET = "raw-uploads"
POLL_S = 0.5
# Status events are applied within a second or two; generous for a busy laptop
EVENT_TIMEOUT_S = 30
# A retried job goes through the real worker: autoscaler scale-out + ffprobe
WORKER_TIMEOUT_S = 300


@pytest.fixture
def created(creator_a: Account) -> Iterator[list[str]]:
    ids: list[str] = []
    yield ids
    for video_id in ids:
        call("DELETE", f"/videos/{video_id}", creator_a.token)


def new_video(creator: Account, created: list[str], size: int = 1000) -> dict[str, str]:
    resp = call(
        "POST",
        "/videos/upload-init",
        creator.token,
        json={
            "title": "Pipeline",
            "filename": "p.mp4",
            "size_bytes": size,
            "content_type": "video/mp4",
        },
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, str] = resp.json()
    created.append(body["video_id"])
    return body


def claim(creator: Account, video_id: str, etag: str = "etag-1") -> dict[str, object]:
    payload = {
        "bucket": RAW_BUCKET,
        "key": f"{creator.tenant_id}/{video_id}/source",
        "etag": etag,
        "size_bytes": 1000,
    }
    result: dict[str, object] = json.loads(in_api("claim", json.dumps(payload)))
    return result


def send(creator: Account, video_id: str, status: JobStatus, **fields: object) -> None:
    event = StatusEvent(
        video_id=uuid.UUID(video_id),
        tenant_id=uuid.UUID(creator.tenant_id),
        status=status,
        worker_id="integration-test",
        **fields,  # type: ignore[arg-type]
    )
    in_api("status", event.model_dump_json())


def status_of(creator: Account, video_id: str) -> dict[str, object]:
    body: dict[str, object] = call("GET", f"/videos/{video_id}/status", creator.token).json()
    return body


def wait_for(creator: Account, video_id: str, wanted: str, timeout_s: float) -> dict[str, object]:
    deadline = time.monotonic() + timeout_s
    while True:
        body = status_of(creator, video_id)
        if body["status"] == wanted or time.monotonic() > deadline:
            return body
        time.sleep(POLL_S)


def test_same_upload_claimed_twice_gives_one_job(creator_a: Account, created: list[str]) -> None:
    """FR-3 / CLAUDE §6.5: the same upload event delivered twice produces one job."""
    video_id = new_video(creator_a, created)["video_id"]
    first = claim(creator_a, video_id, etag="abc123")
    # S3 HEAD quotes ETags, the webhook does not: the same object either way
    second = claim(creator_a, video_id, etag='"abc123"')
    assert first["action"] == "publish"
    assert isinstance(first["job"], dict) and first["job"]["video_id"] == video_id
    assert second == {"action": "duplicate", "job": None}
    assert status_of(creator_a, video_id)["status"] == "UPLOADED"

    in_api("queued", video_id)
    assert status_of(creator_a, video_id)["status"] == "QUEUED"
    # An object the API never issued (or a deleted video) is not a job
    stray = {
        "bucket": RAW_BUCKET,
        "key": f"{creator_a.tenant_id}/{uuid.uuid4()}/source",
        "etag": "x",
        "size_bytes": 1,
    }
    assert json.loads(in_api("claim", json.dumps(stray)))["action"] == "ignore"


def test_completed_video_ignores_late_and_repeated_events(
    creator_a: Account, created: list[str]
) -> None:
    """CLAUDE §4: transitions only move forward; a COMPLETED video is never reverted, and a
    repeated COMPLETED is not metered twice (FR-8)."""
    video_id = new_video(creator_a, created)["video_id"]
    claim(creator_a, video_id)
    in_api("queued", video_id)
    minutes_before = float(in_api("minutes", creator_a.tenant_id))
    ladder = [
        Rendition(
            height=h, bitrate_kbps=b, playlist_key=f"{creator_a.tenant_id}/{video_id}/hls/{h}p.m3u8"
        )
        for h, b in ((1080, 5000), (720, 2800), (480, 1400), (360, 800))
    ]
    send(creator_a, video_id, JobStatus.PROCESSING, queue_wait_seconds=1.5)
    send(
        creator_a,
        video_id,
        JobStatus.COMPLETED,
        duration_s=60.0,
        job_seconds=30.0,
        renditions=ladder,
    )
    assert wait_for(creator_a, video_id, "COMPLETED", EVENT_TIMEOUT_S)["status"] == "COMPLETED"

    # Late and duplicate events, as at-least-once delivery can produce
    send(creator_a, video_id, JobStatus.FAILED, error="late failure")
    send(creator_a, video_id, JobStatus.PROCESSING, delivery_count=1)
    send(
        creator_a,
        video_id,
        JobStatus.COMPLETED,
        duration_s=60.0,
        job_seconds=30.0,
        renditions=ladder,
    )
    # The queue is FIFO with one consumer: once a later sentinel is applied, so are those
    sentinel = new_video(creator_a, created)["video_id"]
    claim(creator_a, sentinel)
    send(creator_a, sentinel, JobStatus.PROCESSING)
    assert wait_for(creator_a, sentinel, "PROCESSING", EVENT_TIMEOUT_S)["status"] == "PROCESSING"

    detail = call("GET", f"/videos/{video_id}", creator_a.token).json()
    assert detail["status"] == "COMPLETED"
    assert [s["status"] for s in detail["timeline"]].count("COMPLETED") == 1
    assert len(detail["renditions"]) == 4
    assert float(in_api("minutes", creator_a.tenant_id)) == pytest.approx(minutes_before + 1.0)


def test_dead_letter_fails_the_video_and_retry_requeues_it(
    creator_a: Account, admin_b: Account, created: list[str]
) -> None:
    """FR-6: a dead-lettered job (here: worker killed on its last delivery, so no FAILED
    event) leaves the video FAILED and retryable. D5: the owner can retry, another tenant
    cannot; the retried job really runs, and a non-video then fails without a retry."""
    video = new_video(creator_a, created)
    video_id = video["video_id"]
    # Played as the bridge before any object exists, so no real webhook can race it
    job = claim(creator_a, video_id)["job"]
    in_api("queued", video_id)
    send(creator_a, video_id, JobStatus.PROCESSING, delivery_count=3)
    in_api("dead_letter", json.dumps(job), "delivery_limit")

    failed = wait_for(creator_a, video_id, "FAILED", EVENT_TIMEOUT_S)
    assert failed["status"] == "FAILED"
    assert failed["retryable"] is True

    # Now the original lands in storage (random bytes). Its real webhook reaches the
    # bridge, whose claim finds the video already past PENDING: no job from that
    put = requests.put(video["upload_url"], data=os.urandom(1000), timeout=HTTP_TIMEOUT_S)
    assert put.status_code == 200

    assert call("POST", f"/videos/{video_id}/retry", admin_b.token).status_code == 404
    retried = call("POST", f"/videos/{video_id}/retry", creator_a.token)
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] in ("QUEUED", "PROCESSING", "FAILED")
    assert retried.json()["attempt"] in (None, 1)  # attempt counter reset (F5)

    # The real worker gets the job; the upload is random bytes, so ffprobe rejects it
    final = wait_for(creator_a, video_id, "FAILED", WORKER_TIMEOUT_S)
    assert final["status"] == "FAILED"
    assert final["retryable"] is False
    assert call("POST", f"/videos/{video_id}/retry", creator_a.token).status_code == 409
