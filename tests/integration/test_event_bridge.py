"""The upload path end to end through the real RustFS webhook and event-bridge.

Behaviour under test: CLAUDE §7.2 (the webhook is authenticated), FR-3 / CLAUDE §6.5 (the
same webhook delivered twice produces one job), A3 §3.1 demo path (upload -> transcode ->
COMPLETED with the A2 ladder, FR-4/FR-5), and a lost upload event is recovered by the
API's reconciliation (CLAUDE §4: a lost webhook is survivable). Uses the CC-BY Big Buck
Bunny clip in samples/.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import quote

import pytest
import requests

from tests.integration.conftest import (
    ROOT,
    Account,
    call,
    in_api,
    post_webhook,
    stack,
)

pytestmark = pytest.mark.integration

CLIP = ROOT / "samples" / "bbb-10s.mp4"
RAW_BUCKET = "raw-uploads"
# Autoscaler scale-out (10 s poll) + worker start + a 10 s 1080p encode on a busy laptop
PIPELINE_TIMEOUT_S = 420
UPLOAD_TIMEOUT_S = 120
POLL_S = 2.0
LADDER_HEIGHTS = [1080, 720, 480, 360]
# Past the reconciler's lost-event window start (presign TTL 15 min + 5 min)
RECOVER_AHEAD_MIN = 25


def webhook(key: str, etag: str, size: int) -> str:
    """A body shaped like RustFS 1.0.7's (key URL-encoded, ETag unquoted)."""
    return json.dumps(
        {
            "EventName": "s3:ObjectCreated:Put",
            "Key": f"{RAW_BUCKET}/{key}",
            "Records": [
                {
                    "eventName": "s3:ObjectCreated:Put",
                    "s3": {
                        "bucket": {"name": RAW_BUCKET},
                        "object": {"key": quote(key, safe=""), "size": size, "eTag": etag},
                    },
                }
            ],
        }
    )


@pytest.fixture
def created(creator_a: Account) -> Iterator[list[str]]:
    ids: list[str] = []
    yield ids
    for video_id in ids:
        call("DELETE", f"/videos/{video_id}", creator_a.token)


def test_webhook_without_the_token_is_refused() -> None:
    """CLAUDE §7.2: nobody but RustFS can enqueue a job."""
    body = webhook("no-tenant/no-video/source", "x", 1)
    assert post_webhook("none", body)[0] == 401
    assert post_webhook("wrong", body)[0] == 401


def test_real_upload_is_transcoded_and_a_replayed_webhook_is_ignored(
    creator_a: Account, created: list[str]
) -> None:
    """The demo path: presigned upload, RustFS webhook, bridge, queue, worker, status
    events, COMPLETED with the four-rung ladder. Then the same webhook again: no new job."""
    size = CLIP.stat().st_size
    init = call(
        "POST",
        "/videos/upload-init",
        creator_a.token,
        json={
            "title": "Big Buck Bunny (10 s)",
            "filename": CLIP.name,
            "size_bytes": size,
            "content_type": "video/mp4",
        },
    )
    assert init.status_code == 201, init.text
    video_id = init.json()["video_id"]
    created.append(video_id)
    with Path(CLIP).open("rb") as f:
        put = requests.put(init.json()["upload_url"], data=f, timeout=UPLOAD_TIMEOUT_S)
    assert put.status_code == 200

    deadline = time.monotonic() + PIPELINE_TIMEOUT_S
    status = ""
    while time.monotonic() < deadline:
        status = call("GET", f"/videos/{video_id}/status", creator_a.token).json()["status"]
        if status in ("COMPLETED", "FAILED"):
            break
        time.sleep(POLL_S)
    assert status == "COMPLETED"

    detail = call("GET", f"/videos/{video_id}", creator_a.token).json()
    steps = [s["status"] for s in detail["timeline"]]
    assert steps[0] == "PENDING" and steps[-1] == "COMPLETED"
    assert steps.index("UPLOADED") < steps.index("PROCESSING")
    assert sorted((r["height"] for r in detail["renditions"]), reverse=True) == LADDER_HEIGHTS
    assert detail["duration_s"] == pytest.approx(10, abs=0.5)
    assert len(detail["attempts"]) == 1
    hls = json.loads(in_api("hls", f"{creator_a.tenant_id}/{video_id}/hls/"))
    assert any(k.endswith("master.m3u8") for k in hls)

    # The same delivery again, as RustFS's redelivery or replay can produce
    key = f"{creator_a.tenant_id}/{video_id}/source"
    code, text = post_webhook("token", webhook(key, put.headers["ETag"].strip('"'), size))
    assert code == 200
    assert json.loads(text)["results"] == [{"key": key, "action": "duplicate"}]
    assert (
        call("GET", f"/videos/{video_id}", creator_a.token).json()["attempts"] == detail["attempts"]
    )


def wait_status(creator: Account, video_id: str, done: tuple[str, ...]) -> str:
    deadline = time.monotonic() + PIPELINE_TIMEOUT_S
    status = ""
    while time.monotonic() < deadline:
        status = call("GET", f"/videos/{video_id}/status", creator.token).json()["status"]
        if status in done:
            break
        time.sleep(POLL_S)
    return status


def test_lost_upload_event_is_recovered_by_reconciliation(
    creator_a: Account, created: list[str]
) -> None:
    """With the bridge down, RustFS cannot deliver the upload event; once the upload URL
    has expired, the API's reconciler finds the object in storage and queues the job."""
    init = call(
        "POST",
        "/videos/upload-init",
        creator_a.token,
        json={
            "title": "Lost event",
            "filename": "x.mp4",
            "size_bytes": 1000,
            "content_type": "video/mp4",
        },
    ).json()
    video_id = init["video_id"]
    created.append(video_id)
    stack("stop", "event-bridge")
    try:
        assert (
            requests.put(init["upload_url"], data=os.urandom(1000), timeout=30).status_code == 200
        )
        assert (
            call("GET", f"/videos/{video_id}/status", creator_a.token).json()["status"] == "PENDING"
        )
        assert int(in_api("recover", str(RECOVER_AHEAD_MIN))) >= 1
        steps = [
            s["status"]
            for s in call("GET", f"/videos/{video_id}", creator_a.token).json()["timeline"]
        ]
        assert "UPLOADED" in steps and "QUEUED" in steps
    finally:
        # --wait: returns once the healthcheck passes, so later calls find it ready
        stack("up", "-d", "--wait", "event-bridge")
    # The job really runs: the bytes are not a video, so the worker rejects it (and the
    # event RustFS replays once the bridge is back is a duplicate, not a second job)
    assert wait_status(creator_a, video_id, ("FAILED", "COMPLETED")) == "FAILED"
    # The bridge is answering again, for whatever runs after this test
    assert post_webhook("none", webhook("x/y/source", "x", 1))[0] == 401
