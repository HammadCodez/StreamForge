"""Upload and video rules, against the live stack through the Nginx gateway.

Behaviour under test: FR-2 (presigned upload, size limit), FR-8 (delete), decision D4
(who sees what) and CLAUDE §4 / §6.5 (another tenant's video is a 404).
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
import requests

from tests.integration.conftest import HTTP_TIMEOUT_S, Account, call, raw_object_exists

pytestmark = pytest.mark.integration

DECLARED_BYTES = 1000


@pytest.fixture
def created(creator_a: Account) -> Iterator[list[str]]:
    """Video ids made by a test; deleted through the API afterwards (objects included)."""
    ids: list[str] = []
    yield ids
    for video_id in ids:
        call("DELETE", f"/videos/{video_id}", creator_a.token)


def upload_init(account: Account, size: int = DECLARED_BYTES) -> requests.Response:
    return call(
        "POST",
        "/videos/upload-init",
        account.token,
        json={
            "title": "Integration clip",
            "filename": "C:\\Users\\someone\\clip.mp4",
            "size_bytes": size,
            "content_type": "video/mp4",
        },
    )


def new_video(account: Account, created: list[str]) -> dict[str, str]:
    resp = upload_init(account)
    assert resp.status_code == 201, resp.text
    body: dict[str, str] = resp.json()
    created.append(body["video_id"])
    return body


def put(url: str, size: int) -> int:
    return requests.put(url, data=os.urandom(size), timeout=HTTP_TIMEOUT_S).status_code


def test_upload_accepts_only_the_declared_size(creator_a: Account, created: list[str]) -> None:
    """FR-2 / CLAUDE §7.3: the size limit is enforced by storage, not only the browser."""
    video = new_video(creator_a, created)
    assert video["status"] == "PENDING"
    assert put(video["upload_url"], DECLARED_BYTES * 2) == 403
    assert put(video["upload_url"], DECLARED_BYTES) == 200
    assert raw_object_exists(f"{creator_a.tenant_id}/{video['video_id']}/source")


def test_over_5gb_is_refused_before_upload(creator_a: Account) -> None:
    """FR-2: files up to 5 GB."""
    assert upload_init(creator_a, size=5 * 1024**3 + 1).status_code == 422


def test_viewer_sees_only_finished_videos(
    creator_a: Account, viewer_a: Account, created: list[str]
) -> None:
    """D4 and the access matrix: viewers watch COMPLETED videos and cannot upload; the
    creator sees their own video in every state."""
    video_id = new_video(creator_a, created)["video_id"]

    assert call("GET", f"/videos/{video_id}", creator_a.token).status_code == 200
    mine = call("GET", "/videos?owner=me", creator_a.token).json()["items"]
    assert video_id in {v["id"] for v in mine}

    assert call("GET", f"/videos/{video_id}", viewer_a.token).status_code == 404
    assert call("GET", f"/videos/{video_id}/status", viewer_a.token).status_code == 404
    library = call("GET", "/videos", viewer_a.token).json()["items"]
    assert video_id not in {v["id"] for v in library}

    assert upload_init(viewer_a).status_code == 403


def test_another_tenants_video_is_not_found(
    creator_a: Account, admin_b: Account, created: list[str]
) -> None:
    """CLAUDE §6.5: a request for another tenant's video gets a 404, even from an admin."""
    video_id = new_video(creator_a, created)["video_id"]
    for method, path, body in [
        ("GET", f"/videos/{video_id}", None),
        ("GET", f"/videos/{video_id}/status", None),
        ("PATCH", f"/videos/{video_id}", {"title": "taken over"}),
        ("DELETE", f"/videos/{video_id}", None),
    ]:
        assert call(method, path, admin_b.token, json=body).status_code == 404, (method, path)
    listed = call("GET", "/videos", admin_b.token).json()["items"]
    assert video_id not in {v["id"] for v in listed}
    # Untouched for its owner
    assert call("GET", f"/videos/{video_id}", creator_a.token).json()["title"] == "Integration clip"


def test_delete_removes_the_original_and_the_record(creator_a: Account) -> None:
    """FR-8: deleting a video removes its stored files, not only the database row."""
    video = upload_init(creator_a).json()
    assert put(video["upload_url"], DECLARED_BYTES) == 200
    key = f"{creator_a.tenant_id}/{video['video_id']}/source"
    assert raw_object_exists(key)

    assert call("DELETE", f"/videos/{video['video_id']}", creator_a.token).status_code == 204
    assert call("GET", f"/videos/{video['video_id']}", creator_a.token).status_code == 404
    assert not raw_object_exists(key)
