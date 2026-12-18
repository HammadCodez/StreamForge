"""Playback of a COMPLETED video through the Nginx edge cache with a signed link.

Behaviour under test: FR-7 (HLS through the edge cache, signed URLs for private videos),
A2 §2.4 (Nginx proxy_cache in front of storage), D4 (any user of the same tenant may watch
a COMPLETED video), CLAUDE §4 (another tenant's video is a 404). One real clip (CC-BY Big
Buck Bunny, samples/bbb-10s.mp4) is transcoded once for the module.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import requests

from tests.integration.conftest import API, ROOT, Account, call, in_api

pytestmark = pytest.mark.integration

GATEWAY = API.removesuffix("/api/v1")
CLIP = ROOT / "samples" / "bbb-10s.mp4"
# Autoscaler scale-out (10 s poll) + worker start + a 10 s 1080p encode on a busy laptop
PIPELINE_TIMEOUT_S = 420
HTTP_TIMEOUT_S = 30
POLL_S = 2.0
LADDER_HEIGHTS = [1080, 720, 480, 360]
# Link lifetime the API promises (4 h); checked loosely against the clock
PLAYBACK_TTL_S = 4 * 3600


@pytest.fixture(scope="module")
def completed(creator_a: Account) -> Iterator[str]:
    """One real clip uploaded through the gateway and transcoded to COMPLETED."""
    init = call(
        "POST",
        "/videos/upload-init",
        creator_a.token,
        json={
            "title": "Playback test (Big Buck Bunny)",
            "filename": CLIP.name,
            "size_bytes": CLIP.stat().st_size,
            "content_type": "video/mp4",
        },
    ).json()
    video_id = init["video_id"]
    try:
        with Path(CLIP).open("rb") as f:
            assert requests.put(init["upload_url"], data=f, timeout=120).status_code == 200
        deadline = time.monotonic() + PIPELINE_TIMEOUT_S
        status = ""
        while time.monotonic() < deadline and status not in ("COMPLETED", "FAILED"):
            time.sleep(POLL_S)
            status = call("GET", f"/videos/{video_id}/status", creator_a.token).json()["status"]
        assert status == "COMPLETED"
        yield video_id
    finally:
        call("DELETE", f"/videos/{video_id}", creator_a.token)


def get(path: str) -> requests.Response:
    return requests.get(GATEWAY + path, timeout=HTTP_TIMEOUT_S)


def test_same_tenant_viewer_plays_the_stream_through_the_edge_cache(
    completed: str, viewer_a: Account
) -> None:
    """D4: a viewer of the same tenant gets a link; the master, a variant playlist and a
    segment load through the gateway; the second viewer's fetch of a segment is a HIT."""
    link = call("GET", f"/videos/{completed}/playback", viewer_a.token)
    assert link.status_code == 200, link.text
    body = link.json()
    assert sorted((r["height"] for r in body["renditions"]), reverse=True) == LADDER_HEIGHTS
    expires_in = int(body["master_url"].split("/")[3]) - time.time()
    assert PLAYBACK_TTL_S - 120 < expires_in <= PLAYBACK_TTL_S

    master = get(body["master_url"])
    assert master.status_code == 200
    assert master.headers["Content-Type"] == "application/vnd.apple.mpegurl"
    variants = [line for line in master.text.splitlines() if line.endswith(".m3u8")]
    assert len(variants) == len(LADDER_HEIGHTS)

    # Relative URLs resolve under the signed path: no further signing per file
    base = body["master_url"].rsplit("/", 1)[0] + "/"
    playlist = get(base + variants[0])
    assert playlist.status_code == 200
    segment = next(line for line in playlist.text.splitlines() if line.endswith(".ts"))
    segment_path = base + variants[0].rsplit("/", 1)[0] + "/" + segment

    first = get(segment_path)
    assert first.status_code == 200
    assert first.headers["Content-Type"] == "video/mp2t"
    assert len(first.content) > 0
    # A2 §2.4 edge cache: the next viewer is served from the gateway, not storage
    second = get(segment_path)
    assert second.headers["X-Cache-Status"] == "HIT"
    assert second.content == first.content

    assert get(body["thumbnail_url"]).status_code == 200


def test_tampered_or_expired_links_are_refused(completed: str, creator_a: Account) -> None:
    """FR-7: the signature binds the video and the expiry."""
    master_url = call("GET", f"/videos/{completed}/playback", creator_a.token).json()["master_url"]
    _, route, sig, expires, tenant, video, name = master_url.split("/")

    flipped = ("A" if sig[0] != "A" else "B") + sig[1:]
    assert get(f"/{route}/{flipped}/{expires}/{tenant}/{video}/{name}").status_code == 403
    # Same signature, a longer expiry: refused (the expiry is signed)
    assert get(f"/{route}/{sig}/{int(expires) + 3600}/{tenant}/{video}/{name}").status_code == 403

    past = int(time.time()) - 60
    expired = in_api("playlink", f"{tenant}/{video}", str(past))
    assert get(expired + name).status_code == 410


def test_other_tenant_and_unfinished_videos_get_no_link(
    completed: str, admin_b: Account, creator_a: Account
) -> None:
    """CLAUDE §4: another tenant's video is a 404. A video not COMPLETED has no stream."""
    assert call("GET", f"/videos/{completed}/playback", admin_b.token).status_code == 404

    pending = call(
        "POST",
        "/videos/upload-init",
        creator_a.token,
        json={
            "title": "Not uploaded",
            "filename": "x.mp4",
            "size_bytes": 1000,
            "content_type": "video/mp4",
        },
    ).json()["video_id"]
    try:
        resp = call("GET", f"/videos/{pending}/playback", creator_a.token)
        assert resp.status_code == 409
        assert resp.json()["detail"]["code"] == "not_ready"
    finally:
        call("DELETE", f"/videos/{pending}", creator_a.token)
