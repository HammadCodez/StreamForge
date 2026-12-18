"""Worker behaviour the architecture promises, against the live stack.

Needs: the stack up, the autoscaler stopped and exactly one worker (these tests read that
worker's metrics), and a clip at E2E_CLIP (Big Buck Bunny,
CC-BY, cut to 30 s; see README). The worker-killed case is run by hand (see README),
because it needs the Docker CLI on the host.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from e2e import pipeline
from shared.contracts.messages import (
    INVALID_INPUT_ERROR_PREFIX,
    JobStatus,
    StatusEvent,
    TranscodeJob,
    hls_prefix,
)
from shared.contracts.names import HLS_BUCKET, RAW_BUCKET

CLIP = Path(os.environ.get("E2E_CLIP", "/samples/bbb-30s.mp4"))
# A 30 s 1080p clip on a 2 vCPU worker; generous so a busy laptop does not flake
TRANSCODE_TIMEOUT_S = 600
FAST_TIMEOUT_S = 90
# Never created by storage-init, so a job naming it fails at download on every attempt
MISSING_BUCKET = "e2e-missing-bucket"
STAGE = "streamforge_worker_stage_seconds_count"
JOBS = "streamforge_worker_jobs_total"

# Events seen for the shared completed job, keyed by video id
job_events: dict[object, list[StatusEvent]] = {}


@pytest.fixture(scope="module")
def completed_job() -> Iterator[TranscodeJob]:
    """One real clip through the worker; shared by the checks that need finished output."""
    if not CLIP.exists():
        pytest.skip(f"clip not found at {CLIP}")
    job = pipeline.new_job()
    pipeline.upload_raw(job, CLIP)
    pipeline.publish(job)
    events = pipeline.wait_for_status(job.video_id, JobStatus.COMPLETED, TRANSCODE_TIMEOUT_S)
    job_events[job.video_id] = events
    yield job
    pipeline.cleanup(job)


def test_real_clip_produces_the_hls_ladder(completed_job: TranscodeJob) -> None:
    events = job_events[completed_job.video_id]
    assert [e.status for e in events] == [JobStatus.PROCESSING, JobStatus.COMPLETED]
    done = events[-1]
    assert done.duration_s and done.job_seconds and done.transcode_seconds
    assert [r.height for r in done.renditions] == [1080, 720, 480, 360]

    keys = set(pipeline.hls_keys(completed_job))
    prefix = hls_prefix(completed_job.tenant_id, completed_job.video_id)
    assert {done.master_key, done.thumbnail_key} <= keys
    for rendition in done.renditions:
        assert rendition.playlist_key in keys
    # 30 s at 4 s segments: every rendition has segments
    for i in range(4):
        assert any(k.startswith(f"{prefix}v{i}/seg_") for k in keys)


def test_completed_video_is_not_reprocessed(completed_job: TranscodeJob) -> None:
    transcodes_before = pipeline.worker_metric(STAGE, 'stage="transcode"')
    skipped_before = pipeline.worker_metric(JOBS, 'outcome="skipped"')

    pipeline.publish(completed_job)  # the same message, delivered again
    events = pipeline.wait_for_status(completed_job.video_id, JobStatus.COMPLETED, FAST_TIMEOUT_S)

    assert JobStatus.PROCESSING not in [e.status for e in events]
    assert pipeline.worker_metric(JOBS, 'outcome="skipped"') == skipped_before + 1
    assert pipeline.worker_metric(STAGE, 'stage="transcode"') == transcodes_before


def test_non_video_upload_is_rejected_before_ffmpeg_runs() -> None:
    job = pipeline.new_job()
    pipeline.upload_raw(job, b"this is a text file, not a video\n" * 100)
    transcodes_before = pipeline.worker_metric(STAGE, 'stage="transcode"')
    try:
        pipeline.publish(job)
        events = pipeline.wait_for_status(job.video_id, JobStatus.FAILED, FAST_TIMEOUT_S)
        failed = events[-1]
        assert failed.error and failed.error.startswith(INVALID_INPUT_ERROR_PREFIX)
        assert pipeline.worker_metric(STAGE, 'stage="transcode"') == transcodes_before
        # Deterministic failure: acked, not retried, not dead-lettered
        assert failed.delivery_count == 0
        assert pipeline.take_from_dlq(job.video_id) is None
    finally:
        pipeline.cleanup(job)


def test_missing_raw_upload_fails_at_once_without_retries() -> None:
    # The raw object was never uploaded (as after a delete): it will never appear, so the job
    # is FAILED as invalid input on the first delivery, acked and kept out of the DLQ
    job = pipeline.new_job()
    try:
        pipeline.publish(job)
        events = pipeline.wait_for_status(job.video_id, JobStatus.FAILED, FAST_TIMEOUT_S)
        failed = events[-1]
        assert failed.error and failed.error.startswith(INVALID_INPUT_ERROR_PREFIX)
        assert failed.delivery_count == 0
        assert [e.delivery_count for e in events if e.status == JobStatus.PROCESSING] == [0]
        assert pipeline.take_from_dlq(job.video_id) is None
    finally:
        pipeline.cleanup(job)


def test_job_failing_every_attempt_lands_in_dlq_with_partial_output_deleted() -> None:
    # The job names a bucket that does not exist: a deployment fault a retry could outlast,
    # so every attempt fails at download and is retried. Objects left by an "earlier partial
    # attempt" are seeded first; compensation must remove them.
    job = pipeline.new_job().model_copy(update={"raw_bucket": MISSING_BUCKET})
    prefix = hls_prefix(job.tenant_id, job.video_id)
    client = pipeline.s3()
    client.put_object(Bucket=HLS_BUCKET, Key=f"{prefix}v0/seg_000.ts", Body=b"partial")
    try:
        pipeline.publish(job)
        events = pipeline.wait_for_status(job.video_id, JobStatus.FAILED, FAST_TIMEOUT_S)
        # 1 delivery + 3 retries (x-delivery-limit 3), FAILED announced on the last one
        assert events[-1].delivery_count == 3
        processing = [e for e in events if e.status == JobStatus.PROCESSING]
        assert [e.delivery_count for e in processing] == [0, 1, 2, 3]
        assert pipeline.take_from_dlq(job.video_id) is not None
        assert pipeline.hls_keys(job) == []
    finally:
        # cleanup deletes the raw key from job.raw_bucket, which does not exist here
        pipeline.cleanup(job.model_copy(update={"raw_bucket": RAW_BUCKET}))
