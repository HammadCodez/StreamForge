"""The demo path in a real browser, driven from here.

Behaviour under test: A3 §3.1 demo path through the web app (upload -> transcode -> watch
with adaptive switching visible, CLAUDE §8), D4 (a viewer of the same tenant can watch;
the studio is not theirs), FR-8 delete. Accounts are seeded here; the browser script
(e2e/browser/demo_path.py) runs in the `browser` service and reports what it saw.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from tests.integration.conftest import NEW_PASSWORD, ROOT, Account, activated, call

pytestmark = pytest.mark.integration

# Pipeline (up to 7 min) plus browser start, two playbacks and the checks
BROWSER_TIMEOUT_S = 900
CLIP = "/samples/bbb-10s.mp4"
LADDER = ["1080p", "720p", "480p", "360p"]
# Optional: a host directory for the run's screenshots (evidence for the report)
SCREENSHOT_DIR_ENV = "BROWSER_SCREENSHOTS"


def run_browser(creator: Account, viewer: Account) -> dict[str, object]:
    docker = shutil.which("docker")
    assert docker, "docker CLI not found"
    argv = [docker, "compose", "--profile", "test", "run", "--rm"]
    argv += ["-e", f"CREATOR_EMAIL={creator.email}", "-e", f"VIEWER_EMAIL={viewer.email}"]
    argv += ["-e", f"PASSWORD={NEW_PASSWORD}", "-e", f"CLIP={CLIP}"]
    shots = os.environ.get(SCREENSHOT_DIR_ENV)
    if shots:
        argv += ["-v", f"{shots}:/out", "-e", "OUT=/out"]
    argv.append("browser")
    out = subprocess.run(  # noqa: S603  # fixed argv, no shell
        argv, cwd=ROOT, capture_output=True, text=True, timeout=BROWSER_TIMEOUT_S, check=False
    )
    lines = [line for line in out.stdout.splitlines() if line.startswith("{")]
    assert lines, f"no report from the browser run:\n{out.stdout[-2000:]}\n{out.stderr[-2000:]}"
    report: dict[str, object] = json.loads(lines[-1])
    return report


def test_demo_path_in_a_real_browser(admin_a: Account) -> None:
    creator = activated(admin_a, "creator")
    viewer = activated(admin_a, "viewer")
    try:
        report = run_browser(creator, viewer)
        assert report["ok"] is True, report.get("error")
        assert report["s22_steps"] == ["PENDING", "UPLOADED", "QUEUED", "PROCESSING", "COMPLETED"]
        assert report["s22_renditions"] == LADDER
        assert report["s11_pinned_height"] == "360p"
        assert report["s10_thumbnail"] is True
        assert report["viewer_played"] is True
        assert report["viewer_studio"] == "not found"
        assert report["deleted"] is True
        assert report["page_errors"] == []
    finally:
        # Whatever happened in the browser, nothing it uploaded is left behind
        page = call("GET", "/videos?page_size=100", creator.token).json()
        for video in page.get("items", []):
            call("DELETE", f"/videos/{video['id']}", creator.token)
